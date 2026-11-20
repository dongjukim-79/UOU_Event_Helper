// Apps Script 전역 서비스를 흉내 낸 가짜 — backend/app/attendee/gas/Code.gs를 node vm에서 돌린다.
// 문서 서술(속성 9KB·전체 500KB, 캐시 만료, 잠금 tryLock 반환값, setValues, ' 접두 글자 강제)을 흉내 낸 것이라
// 실제 동작(잠금 대기, 셀 한도, 302, ' 접두 저장, 동시 실행)과 다를 수 있다 — 그래서 로컬 재검증(R15)이 필수다.
// 지어낸 값만 쓴다(설계 9장). 시제품: _local/research/stage5/local-probe/harness.js
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const crypto = require('crypto');

const GAS = path.resolve(__dirname, '..', '..', 'app', 'attendee', 'gas');
const PROP_VALUE_MAX = 9 * 1024;          // 할당량 표 '9KB' — UTF-8 바이트로 잰다(4-2)
const PROP_TOTAL_MAX = 500 * 1024;
const CELL_MAX = 50000;
const FORMULA_HEADS = '=+-@＝＋－＠';

const bytesSigned = (buf) => Array.from(buf, (b) => (b > 127 ? b - 256 : b));   // Apps Script Byte[]는 부호 있는 값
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
    deleteRow(r) { if (r < 1 || r > rows.length) throw new Error('row out of range'); rows.splice(r - 1, 1); },
    deleteRows(r, n) { rows.splice(r - 1, n); },
    appendRow(r) { rec.appendRow++; rows.push(r.map(String)); return sh; },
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
                if (s.startsWith("'")) s = s.slice(1);                       // 시트처럼 ' 는 글자 강제 표시로 빠진다(B-9로 확인)
                else {
                  const t = s.replace(/^\s+/, '');
                  if (t && FORMULA_HEADS.includes(t[0])) { rec.formulas.push(s); s = '#FORMULA:' + s; }
                }
              }
              target[c - 1 + j] = s;
            });
          });
        },
        setValue: (v) => { rec.setValue++; (rows[r - 1] = rows[r - 1] || [])[c - 1] = v; },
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
  const rec = { setValue: 0, appendRow: 0, raw: [], formulas: [], flush: 0, xframe: [], logs: [], evaluate: 0 };
  const triggers = [];
  let pageOverride = opts.page === undefined ? null : opts.page;

  const propTotal = () => [...props].reduce((a, [k, v]) => a + utf8Len(k) + utf8Len(v), 0);
  const htmlOut = (html) => {
    const o = { _html: html, _title: '', _meta: {}, _xframe: null,
      setTitle(t) { o._title = t; return o; },
      addMetaTag(n, c) { if (!['viewport', 'apple-mobile-web-app-capable', 'mobile-web-app-capable', 'google-site-verification'].includes(n)) throw new Error('meta not allowed'); o._meta[n] = c; return o; },
      setXFrameOptionsMode(m) { rec.xframe.push(m); o._xframe = m; return o; },
      setSandboxMode() { return o; },
      getContent: () => o._html };
    return o;
  };
  const readPage = (name) => {
    if (name === 'Page' && pageOverride !== null) return pageOverride;
    const f = path.join(GAS, name + '.html');
    if (!fs.existsSync(f)) throw new Error('No HTML file named ' + name + ' was found.');
    return fs.readFileSync(f, 'utf8');
  };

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
      getDocumentLock: () => null,                                    // 웹 앱에서는 null(4-5)
    },
    SpreadsheetApp: {
      getActiveSpreadsheet: () => ({
        getSheetByName: (n) => sheets.get(n) || null,
        insertSheet: (n) => { if (sheets.has(n)) throw new Error('A sheet with the name "' + n + '" already exists.'); const s = makeSheet(n, rec); sheets.set(n, s); return s; },
        deleteSheet: (s) => sheets.delete(s.getName()),
        getSheets: () => [...sheets.values()],
      }),
      flush: () => { rec.flush++; },
    },
    Utilities: {
      computeHmacSha256Signature: (msg, key) => bytesSigned(crypto.createHmac('sha256', toBuf(key)).update(toBuf(msg)).digest()),
      computeDigest: (_alg, s) => bytesSigned(crypto.createHash('sha256').update(toBuf(s)).digest()),
      DigestAlgorithm: { SHA_256: 'SHA_256' }, Charset: { UTF_8: 'UTF_8' },
      base64EncodeWebSafe: (b) => toBuf(b).toString('base64').replace(/\+/g, '-').replace(/\//g, '_'),
      base64Encode: (b) => toBuf(b).toString('base64'),
      base64Decode: (s) => bytesSigned(Buffer.from(s, 'base64')),
      newBlob: (s) => ({ getBytes: () => bytesSigned(Buffer.from(String(s), 'utf8')) }),
      getUuid: () => crypto.randomUUID(),
      // SimpleDateFormat 중 Code.gs가 쓰는 것만(yyyy·MM·M·dd·d·HH·mm·u). 시간대는 Asia/Seoul(+9, 서머타임 없음)만
      formatDate: (d, tz, fmt) => {
        if (tz !== 'Asia/Seoul') throw new Error('하네스는 Asia/Seoul만 압니다');
        const k = new RealDate(d.getTime() + 9 * 3600e3);
        const pad = (n) => String(n).padStart(2, '0');
        const map = { yyyy: String(k.getUTCFullYear()), MM: pad(k.getUTCMonth() + 1), M: String(k.getUTCMonth() + 1), dd: pad(k.getUTCDate()),
                      d: String(k.getUTCDate()), HH: pad(k.getUTCHours()), mm: pad(k.getUTCMinutes()), u: String(((k.getUTCDay() + 6) % 7) + 1) };
        return fmt.replace(/yyyy|MM|M|dd|d|HH|mm|u/g, (t) => map[t]);
      },
    },
    ContentService: {
      MimeType: { JSON: 'application/json' },
      createTextOutput: (t) => ({ _text: t, _mime: 'text/plain', setMimeType(m) { this._mime = m; return this; }, getContent() { return this._text; } }),
    },
    HtmlService: {
      createTemplateFromFile: (name) => {
        const src = readPage(name);
        const t = {
          evaluate() {
            rec.evaluate++;
            // 실제 템플릿 문법 중 강제 출력(<?!= ?>)과 출력(<?= ?>)만 흉내
            const html = src.replace(/<\?!=\s*([\s\S]*?)\s*\?>/g, (_, ex) => String(vm.runInNewContext(ex, t)))
              .replace(/<\?=\s*([\s\S]*?)\s*\?>/g, (_, ex) => String(vm.runInNewContext(ex, t)).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`));
            return htmlOut(html);
          },
        };
        return t;
      },
      createHtmlOutputFromFile: (name) => htmlOut(readPage(name)),
      createHtmlOutput: (h) => htmlOut(h),
      XFrameOptionsMode: { ALLOWALL: 'ALLOWALL', DEFAULT: 'DEFAULT' },
      SandboxMode: { IFRAME: 'IFRAME' },
    },
    Session: { getScriptTimeZone: () => (opts.tz === undefined ? 'Asia/Seoul' : opts.tz) },
    ScriptApp: {
      getProjectTriggers: () => { if (opts.noScriptApp) throw new Error('권한 없음'); return triggers.map((x) => ({ getHandlerFunction: () => x.fn, _t: x })); },
      newTrigger: (fn) => {
        const t = { fn, kind: null, days: null, hour: null };
        const b = { timeBased: () => { t.kind = 'time'; return b; }, everyDays: (n) => { t.days = n; return b; }, atHour: (h) => { t.hour = h; return b; }, create: () => { triggers.push(t); return t; } };
        return b;
      },
      deleteTrigger: (x) => { const i = triggers.indexOf(x._t); if (i >= 0) triggers.splice(i, 1); },
    },
    Logger: { log: (...a) => rec.logs.push(a.join(' ')) },
  };
  const ctx = vm.createContext(g);
  vm.runInContext(fs.readFileSync(path.join(GAS, 'Code.gs'), 'utf8'), ctx, { filename: 'Code.gs' });
  const plain = (x) => JSON.parse(JSON.stringify(x));
  const H = {
    ctx, props, sheets, cache, lock, rec, clock, triggers,
    setPage(s) { pageOverride = s; },
    post(body, parameter) { return JSON.parse(ctx.doPost({ postData: { contents: typeof body === 'string' ? body : JSON.stringify(body) }, parameter: parameter || {} }).getContent()); },
    get(params) { return ctx.doGet({ parameter: params }); },
    submit(payload) { return plain(ctx.submit(JSON.parse(JSON.stringify(payload)))); },
    cols(kind) { return plain(ctx.COLS[kind]); },
    sheet(prefix, e) { return sheets.get(prefix + e) || null; },
    rows(prefix, e) {
      const sh = sheets.get(prefix + e);
      if (!sh) return [];
      const [head, ...rest] = sh._rows;
      return rest.map((r) => Object.fromEntries(head.map((h, i) => [h, r[i]])));
    },
  };
  return H;
}

// ---- 로컬 앱 쪽 규칙(파이썬 app/attendee/gas/__init__.py와 같은 식) ------------------------------------------
const b64u = (buf) => buf.toString('base64').replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const newToken = (bytes = 16) => b64u(crypto.randomBytes(bytes));
const tokenHash = (t) => crypto.createHash('sha256').update(t, 'utf8').digest('hex');
function deriveKey(admin, purpose, e, v) {
  return crypto.createHmac('sha256', Buffer.from(admin, 'utf8')).update(purpose + '|' + e + (v === undefined ? '' : '|' + v)).digest();
}
function personalLink(admin, { e, r, expMs, v }) {
  const x = Math.floor(expMs / 60000).toString(36);
  const s = b64u(crypto.createHmac('sha256', deriveKey(admin, 'link', e, v)).update(`${e}|${r}|${x}|${v}`).digest()).slice(0, 22);
  return { e, p: 's', r, x, v: String(v), s };
}

module.exports = { create, newToken, tokenHash, deriveKey, personalLink, b64u, GAS };
