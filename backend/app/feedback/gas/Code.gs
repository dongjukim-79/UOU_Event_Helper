// uou-event-helper-inbox script_version: 1
/**
 * @OnlyCurrentDoc
 *
 * 행사도우미 '요청함' — 동료가 앱의 기능 요청 탭에서 보낸 요청을 관리자의 구글 시트 하나에 모은다.
 * docs/stage7-design.md 3-3-2·3-3-7·3-3-9, 4장 S9·S13·S14·S19, 5-3. 이 파일에는 비밀값이 없다.
 * 5단계 참석자 페이지 스크립트(app/attendee/gas/Code.gs)와 따로 배포하고, 판도 따로 센다(질문 33).
 *
 * 설치(관리자가 한 번, 부서 gmail): 새 스프레드시트 → 확장 프로그램 → Apps Script → 이 파일·appsscript.json 붙여 넣기 →
 *   프로젝트 설정 → 스크립트 속성 ADMIN_KEY(앱이 만든 43자) → 배포 → 웹 앱(실행: 나, 액세스: 모든 사용자).
 *   보관 기한 자동 삭제를 켜려면 편집기에서 installTrigger 함수를 한 번 실행한다.
 * 시트·스크립트를 누구와도 공유하지 않는다(S13 — 편집자 = 관리 열쇠와 모든 요청을 보는 사람).
 *
 * 두 층의 자격(S9)
 *   동료 제출 토큰 t   동료마다 하나(22자). 시트 탭 tokens에는 SHA-256 해시와 라벨만 둔다(이름 없음).
 *                      토큰은 비밀이 아니지만 퍼지면 스팸이 들어오므로 관리자가 라벨 단위로 폐기한다.
 *                      할 수 있는 일: submit(요청 한 건 넣기), status(자기 라벨 요청의 상태·답만 보기).
 *   관리 열쇠 key      스크립트 속성 ADMIN_KEY(32자 이상). 할 수 있는 일: ping·export·clear·reply·purge·tokens·rotate.
 *   둘 다 POST 본문에만 온다. 주소에 key·t가 오면 거부한다. 한 본문에 둘을 섞으면 거부한다.
 *
 * 진입점
 *   doPost(e)         모든 요청. 본문 JSON {op, t | key, …}
 *   doGet(e)          쓰지 않는다(늘 forbidden)
 *   purgeExpired()    매일 도는 시간 기반 트리거(최종 상태 + 90일 지난 행 지우기)
 *   installTrigger()  편집기에서 한 번 실행(트리거 설치, 이미 있으면 그대로)
 *   그 밖의 함수는 이름 끝이 _ 라서 밖에서 부를 수 없다.
 *
 * 응답은 늘 JSON 객체 {ok:true, …} 또는 {ok:false, code}. 자격이 틀린 경우(없음·틀림·폐기·섞임·주소에 자격·모르는 op)는
 * 모두 똑같이 {ok:false, code:'forbidden'}이다 — 무엇이 틀렸는지 알려 주지 않는다(균일 응답).
 */

var SCRIPT_VERSION = 1;
var CODE_SHA = '8b8f2e0dd18dd9555cb8c882747b16f335bfd187229bf710847da6e7cc590962';
var SCHEMA_VERSION = 1;
var APP = 'uou-event-helper-inbox';

var KINDS = ['feature', 'bug', 'question'];                                     // contracts.FRKind
var STATUSES = ['접수', '검토 중', '채택', '보류', '범위 밖', '답변', '중복', '반영됨'];   // contracts.FRStatus
var FINAL = ['채택', '보류', '범위 밖', '답변', '중복', '반영됨'];                  // contracts.FR_FINAL_STATUSES(결정 42)
var LABEL_RE = /^(?:admin|c[0-9]{2,4})$/;                                       // contracts.FR_LABEL_RE
var HINT_RE = /^[a-z0-9_]{1,40}$/;                                              // contracts.FR_MODULE_HINT_RE
var FRID_RE = /^[A-Za-z0-9_-]{22}$/;                                            // contracts.FR_ID_RE
var HASH_RE = /^[0-9a-f]{64}$/;
var TOKEN_RE = /^[A-Za-z0-9_-]{16,64}$/;
var KEY_RE = /^[A-Za-z0-9_-]{32,128}$/;
var SID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$/;                                // 앱이 지은 보내기 id(다시 보내기 중복 막기)
var ERR_CODE_RE = /^[A-Za-z0-9_.:-]{1,40}$/;
// 입력 길이(contracts.FeatureRequestDraft·FRContext와 같은 값)
var LIMITS = { text: 2000, reply: 1000, app_version: 40, os: 40, route: 80, module: 40, last_error_code: 40 };
var CONTEXT_KEYS = ['app_version', 'os', 'route', 'module', 'last_error_code'];
var PER_DAY = 20;                                 // 토큰(라벨)당 24시간 접수 상한
var PER_MIN = 30;                                 // 전체 분당 접수 상한
var KEEP_DAYS = 90;                               // 최종 상태 + 90일 뒤 행 삭제(질문 42)
var EXPORT_DEFAULT = 100;
var EXPORT_MAX = 500;
var IDS_MAX = 500;                                // clear·purge·reply 한 번에
var STATUS_MAX = 200;                             // status 한 번에 돌려주는 행
var LOCK_MS = 15000;
var POST_MAX = 1000000;
var PROP_MAX_BYTES = 8500;                        // 스크립트 속성 값 하나(UTF-8 바이트) — 할당량 '9KB' 안쪽
var PROP_QUOTA = 500 * 1024;
var EXPIRE_EVERY_MS = 3600000;                    // 게으른 만료는 한 시간에 한 번까지
var FORMULA_HEADS = '=+-@＝＋－＠';
var TAB_REQ = 'requests';
var TAB_TOK = 'tokens';
var COLS = ['fr_id', 'seq', 'at', 'label', 'kind_user', 'module_hint', 'text', 'context', 'app_version',
            'status', 'reply', 'updated_at', 'final_at', 'sid'];
var EXPORT_COLS = COLS.filter(function (c) { return c !== 'sid'; });
var TOKEN_COLS = ['label', 'token_sha', 'created_at', 'revoked_at'];
var COLLEAGUE_OPS = ['submit', 'status'];
var ADMIN_OPS = ['ping', 'export', 'clear', 'reply', 'purge', 'tokens', 'rotate'];

// =============================================================================== 진입점
function doGet(e) {
  return json_({ ok: false, code: 'forbidden' });
}

function doPost(e) {
  var now = now_();
  var p = (e && e.parameter) || {};
  if (has_(p, 'key') || has_(p, 't')) return deny_();                          // 자격은 본문에만
  var raw = (e && e.postData && e.postData.contents) || '';
  if (typeof raw !== 'string' || !raw || raw.length > POST_MAX) return deny_();
  var body;
  try { body = JSON.parse(raw); } catch (err) { return deny_(); }
  if (!body || typeof body !== 'object' || Array.isArray(body)) return deny_();
  var op = typeof body.op === 'string' ? body.op : '';
  var out;
  try {
    if (COLLEAGUE_OPS.indexOf(op) >= 0) {
      if (has_(body, 'key')) return deny_();
      var label = tokenLabel_(body.t);
      if (!label) return deny_();
      lazyExpire_(now);
      out = op === 'submit' ? opSubmit_(body, label, now) : opStatus_(body, label);
    } else {
      if (has_(body, 't')) return deny_();
      var admin = adminKey_();                                               // 비었거나 32자 미만이면 관리 요청 전부 거부
      if (!admin || typeof body.key !== 'string' || !safeEq_(body.key, admin)) return deny_();
      if (ADMIN_OPS.indexOf(op) < 0) return json_({ ok: false, code: 'bad_op' });
      lazyExpire_(now);
      switch (op) {
        case 'ping': out = opPing_(now); break;
        case 'export': out = opExport_(body); break;
        case 'clear': out = opClear_(body); break;
        case 'reply': out = opReply_(body, now); break;
        case 'purge': out = opPurge_(body, now); break;
        case 'tokens': out = opTokens_(body, now); break;
        default: out = opRotate_(body, admin); break;
      }
    }
  } catch (err2) {
    out = { ok: false, code: (err2 && err2.reqCode) || 'error' };
    if (err2 && err2.reqField) out.field = err2.reqField;
  }
  return json_(out);
}

// =============================================================================== 트리거
function purgeExpired() {
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(LOCK_MS)) return 0;
  try { return expire_(now_(), 'expired'); } finally { lock.releaseLock(); }
}

function installTrigger() {
  var have = ScriptApp.getProjectTriggers().filter(function (t) { return t.getHandlerFunction() === 'purgeExpired'; });
  if (have.length) return '이미 켜져 있습니다';
  ScriptApp.newTrigger('purgeExpired').timeBased().everyDays(1).atHour(4).create();
  return '켰습니다';
}

// =============================================================================== 동료(제출 토큰)
// 본문 {op:'submit', t, sid?, req:{kind_user, module_hint?, text, context?, app_version?}} → {ok, fr_id, at, dup?}
function opSubmit_(b, label, now) {
  var r = b.req;
  if (!r || typeof r !== 'object' || Array.isArray(r)) fail_('bad_request', 'req');
  var kind = str_(r.kind_user);
  if (KINDS.indexOf(kind) < 0) fail_('bad_request', 'kind_user');
  var hint = r.module_hint === undefined || r.module_hint === null ? '' : r.module_hint;
  if (typeof hint !== 'string' || (hint !== '' && !HINT_RE.test(hint))) fail_('bad_request', 'module_hint');
  var text = cleanText_(r.text, LIMITS.text, 'text', true);
  var ctx = context_(r.context);
  var ver = r.app_version === undefined || r.app_version === null ? '' : cleanLine_(r.app_version, LIMITS.app_version, 'app_version');
  if (!ver && ctx) ver = ctx.app_version || '';
  var sid = b.sid === undefined || b.sid === null ? '' : str_(b.sid);
  if (sid && !SID_RE.test(sid)) fail_('bad_request', 'sid');
  if (!perMinute_(now, false)) return { ok: false, code: 'rate' };            // 이미 찼으면 잠금 전에 거절(세지 않음)
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(LOCK_MS)) return { ok: false, code: 'busy' };              // 반환값 확인, 실패면 아무것도 쓰지 않는다
  try {
    var now2 = now_();
    var sh = sheet_(TAB_REQ, COLS, true);
    var rows = readAll_(sh, COLS.length);
    var dayAgo = now2.getTime() - 86400000, n24 = 0, maxSeq = 0;
    for (var i = 0; i < rows.length; i++) {
      var row = rows[i];
      maxSeq = Math.max(maxSeq, num_(row[1]));
      if (unq_(row[3]) !== label) continue;
      if (sid && unq_(row[13]) === sid) return { ok: true, fr_id: unq_(row[0]), at: unq_(row[2]), dup: true };
      var at = Date.parse(unq_(row[2]));
      if (!isNaN(at) && at > dayAgo) n24++;
    }
    if (n24 >= PER_DAY) return { ok: false, code: 'rate' };
    if (!perMinute_(now2, false)) return { ok: false, code: 'rate' };          // 분당 상한은 **접수한 건**만 센다
    var seq = Math.max(getNum_('SEQ'), maxSeq) + 1;                            // 속성을 잃어도 시트 최대값 위로
    setNum_('SEQ', seq);
    var frId = newId_(rows);
    var iso = now2.toISOString();
    writeRow_(sh, rows.length + 2, [frId, String(seq), iso, label, kind, hint, text, ctx ? JSON.stringify(ctx) : '',
                                    ver, '접수', '', iso, '', sid]);
    SpreadsheetApp.flush();
    perMinute_(now2, true);                                                    // 거절된 시도(하루 상한·중복)는 전역 상한을 쓰지 않는다
    return { ok: true, fr_id: frId, at: iso };
  } finally { lock.releaseLock(); }
}

// 본문 {op:'status', t, fr_ids?} → {ok, items:[{fr_id, at, status, reply, updated_at}]} — 그 라벨 행만, 원문·라벨·seq 없음
function opStatus_(b, label) {
  var want = null;
  if (b.fr_ids !== undefined && b.fr_ids !== null) want = idSet_(b.fr_ids, STATUS_MAX, 'fr_ids');
  var sh = sheet_(TAB_REQ, COLS, false);
  var rows = sh ? readAll_(sh, COLS.length) : [];
  var mine = rows.filter(function (row) {
    return unq_(row[3]) === label && (!want || want[unq_(row[0])]);
  });
  mine.sort(function (x, y) { return num_(y[1]) - num_(x[1]); });
  return {
    ok: true,
    items: mine.slice(0, STATUS_MAX).map(function (row) {
      return { fr_id: unq_(row[0]), at: unq_(row[2]), status: unq_(row[9]), reply: unq_(row[10]), updated_at: unq_(row[11]) };
    })
  };
}

// =============================================================================== 관리(관리 열쇠)
function opPing_(now) {
  var trig = null;
  try {
    trig = ScriptApp.getProjectTriggers().some(function (t) { return t.getHandlerFunction() === 'purgeExpired'; });
  } catch (err) { trig = null; }
  var sh = sheet_(TAB_REQ, COLS, false);
  return {
    ok: true, app: APP, script_version: SCRIPT_VERSION, code_sha: CODE_SHA, schema_version: SCHEMA_VERSION,
    tz: Session.getScriptTimeZone(), trigger: trig, now: now.toISOString(),
    rows: sh ? Math.max(0, sh.getLastRow() - 1) : 0, last_seq: getNum_('SEQ'),
    prop_bytes: propBytes_(), prop_quota: PROP_QUOTA, log: parse_(props_().getProperty('LOG'))
  };
}

// 본문 {op:'export', key, after_seq?, limit?} → {ok, schema_version, columns, rows, next_seq} — seq 커서(5단계 2-7 본보기)
function opExport_(b) {
  var after = b.after_seq === undefined || b.after_seq === null ? 0 : b.after_seq;
  if (typeof after !== 'number' || !(after >= 0) || Math.floor(after) !== after) fail_('bad_request', 'after_seq');
  var limit = b.limit === undefined || b.limit === null ? EXPORT_DEFAULT : b.limit;
  if (typeof limit !== 'number' || !(limit >= 1) || Math.floor(limit) !== limit) fail_('bad_request', 'limit');
  limit = Math.min(EXPORT_MAX, limit);
  var base = { ok: true, schema_version: SCHEMA_VERSION, columns: EXPORT_COLS, rows: [], next_seq: after };
  var sh = sheet_(TAB_REQ, COLS, false);
  var rows = sh ? readAll_(sh, COLS.length) : [];
  var take = rows.filter(function (row) { return num_(row[1]) > after; });
  take.sort(function (x, y) { return num_(x[1]) - num_(y[1]); });
  take = take.slice(0, limit);
  if (!take.length) return base;
  base.rows = take.map(function (row) {
    var out = [];
    COLS.forEach(function (c, ci) { if (c !== 'sid') out.push(unq_(row[ci])); });
    return out;
  });
  base.next_seq = num_(take[take.length - 1][1]);
  return base;
}

// 본문 {op:'clear', key, fr_ids} → {ok, cleared, missing} — 가져온 행의 text·context를 비운다(국외 보관 최소화)
function opClear_(b) {
  var want = idSet_(b.fr_ids, IDS_MAX, 'fr_ids');
  return locked_(function () {
    var sh = sheet_(TAB_REQ, COLS, false);
    var rows = sh ? readAll_(sh, COLS.length) : [];
    var seen = {}, n = 0;
    for (var i = 0; i < rows.length; i++) {
      var id = unq_(rows[i][0]);
      if (!want[id]) continue;
      seen[id] = true;
      sh.getRange(i + 2, 7, 1, 2).setValues([['', '']]);                    // text·context
      n++;
    }
    if (n) SpreadsheetApp.flush();
    return { ok: true, cleared: n, missing: missing_(want, seen) };
  });
}

// 본문 {op:'reply', key, items:[{fr_id, status, reply?}]} → {ok, updated, missing}
//   최종 상태(FINAL)가 되면 final_at = 지금(이미 최종이면 처음 날 유지), 최종이 아니게 되면 final_at을 비운다
function opReply_(b, now) {
  var items = b.items;
  if (!Array.isArray(items) || !items.length || items.length > IDS_MAX) fail_('bad_request', 'items');
  var want = {};
  items.forEach(function (it) {
    if (!it || typeof it !== 'object' || Array.isArray(it)) fail_('bad_request', 'items');
    var id = str_(it.fr_id);
    if (!FRID_RE.test(id) || want[id]) fail_('bad_request', 'fr_id');
    var st = str_(it.status);
    if (STATUSES.indexOf(st) < 0) fail_('bad_request', 'status');
    want[id] = { status: st, reply: cleanText_(it.reply, LIMITS.reply, 'reply', false) };
  });
  return locked_(function () {
    var sh = sheet_(TAB_REQ, COLS, false);
    var rows = sh ? readAll_(sh, COLS.length) : [];
    var seen = {}, n = 0, iso = now_().toISOString();
    for (var i = 0; i < rows.length; i++) {
      var id = unq_(rows[i][0]);
      var w = want[id];
      if (!w) continue;
      seen[id] = true;
      var wasFinal = unq_(rows[i][12]);
      var fin = FINAL.indexOf(w.status) >= 0 ? (wasFinal || iso) : '';
      writeCells_(sh, i + 2, 10, [w.status, w.reply, iso, fin]);           // status·reply·updated_at·final_at
      n++;
    }
    if (n) SpreadsheetApp.flush();
    return { ok: true, updated: n, missing: missing_(want, seen) };
  });
}

// 본문 {op:'purge', key, fr_ids} → 그 행 지움 | {op:'purge', key, expired:true} → 기한 지난 행만 지금 지움
function opPurge_(b, now) {
  if (b.expired === true) return locked_(function () { return { ok: true, deleted: expire_(now_(), 'manual'), remaining: count_() }; });
  var want = idSet_(b.fr_ids, IDS_MAX, 'fr_ids');
  return locked_(function () {
    var sh = sheet_(TAB_REQ, COLS, false);
    var rows = sh ? readAll_(sh, COLS.length) : [];
    var del = 0;
    for (var r = rows.length - 1; r >= 0; r--) {                             // 아래부터 지워 행 번호가 밀리지 않게
      if (want[unq_(rows[r][0])]) { sh.deleteRow(r + 2); del++; }
    }
    if (del) SpreadsheetApp.flush();
    return { ok: true, deleted: del, remaining: count_() };
  });
}

// 본문 {op:'tokens', key, action:'list'} → {ok, tokens:[{label, created_at, revoked_at}]} (해시는 돌려주지 않는다)
//      {op:'tokens', key, action:'add', label, token_sha, replace?} → {ok, label} (replace면 그 라벨의 옛 토큰을 폐기)
//      {op:'tokens', key, action:'revoke', label} → {ok, label, revoked}
function opTokens_(b, now) {
  var action = str_(b.action);
  if (action === 'list') {
    var shL = sheet_(TAB_TOK, TOKEN_COLS, false);
    var all = shL ? readAll_(shL, TOKEN_COLS.length) : [];
    return { ok: true, tokens: all.map(function (row) { return { label: unq_(row[0]), created_at: unq_(row[2]), revoked_at: unq_(row[3]) }; }) };
  }
  if (action !== 'add' && action !== 'revoke') fail_('bad_request', 'action');
  var label = str_(b.label);
  if (!LABEL_RE.test(label)) fail_('bad_request', 'label');
  var h = '';
  if (action === 'add') {
    h = str_(b.token_sha);
    if (!HASH_RE.test(h)) fail_('bad_request', 'token_sha');
  }
  return locked_(function () {
    var sh = sheet_(TAB_TOK, TOKEN_COLS, true);
    var rows = readAll_(sh, TOKEN_COLS.length);
    var iso = now_().toISOString(), active = [];
    for (var i = 0; i < rows.length; i++) {
      if (action === 'add' && unq_(rows[i][1]) === h) return { ok: false, code: 'bad_request', field: 'token_sha' };
      if (unq_(rows[i][0]) === label && !unq_(rows[i][3])) active.push(i);
    }
    if (action === 'add' && active.length && b.replace !== true) return { ok: false, code: 'exists' };
    active.forEach(function (i2) { writeCells_(sh, i2 + 2, 4, [iso]); });
    if (action === 'revoke') { if (active.length) SpreadsheetApp.flush(); return { ok: true, label: label, revoked: active.length }; }
    writeRow_(sh, rows.length + 2, [label, h, iso, '']);
    SpreadsheetApp.flush();
    return { ok: true, label: label };
  });
}

// 본문 {op:'rotate', key, new_key} → {ok} — 관리 열쇠 바꾸기. 새 열쇠는 돌려주지 않는다
function opRotate_(b, admin) {
  var nk = str_(b.new_key);
  if (!KEY_RE.test(nk) || nk === admin) fail_('bad_request', 'new_key');
  return locked_(function () {
    props_().setProperty('ADMIN_KEY', nk);
    return { ok: true, rotated: true };
  });
}

// =============================================================================== 보관 기한(질문 42)
function lazyExpire_(now) {
  try {
    if (now.getTime() - getNum_('EXP_AT') < EXPIRE_EVERY_MS) return;
    var lock = LockService.getScriptLock();
    if (!lock.tryLock(1000)) return;                                         // 게으른 만료는 기다리지 않는다
    try { expire_(now, 'lazy'); } finally { lock.releaseLock(); }
  } catch (err) { /* 게으른 만료 실패는 요청을 막지 않는다 */ }
}

// 최종 상태가 된 지 KEEP_DAYS가 지난 행을 지운다. 잠금은 부르는 쪽이 잡는다. 지운 수를 돌려준다(값은 남기지 않음)
function expire_(now, how) {
  setNum_('EXP_AT', now.getTime());
  var sh = sheet_(TAB_REQ, COLS, false);
  if (!sh) return 0;
  var rows = readAll_(sh, COLS.length);
  var cut = now.getTime() - KEEP_DAYS * 86400000, del = 0;
  for (var r = rows.length - 1; r >= 0; r--) {
    var f = Date.parse(unq_(rows[r][12]));
    if (!isNaN(f) && f <= cut && FINAL.indexOf(unq_(rows[r][9])) >= 0) { sh.deleteRow(r + 2); del++; }
  }
  if (del) {
    SpreadsheetApp.flush();
    putJson_('LOG', { deleted: del, at: now.toISOString(), trigger: how });
  }
  return del;
}

// =============================================================================== 자격
function tokenLabel_(t) {
  if (typeof t !== 'string' || !TOKEN_RE.test(t)) return null;
  var sh = sheet_(TAB_TOK, TOKEN_COLS, false);
  if (!sh) return null;
  var h = sha256hex_(t), found = null;
  readAll_(sh, TOKEN_COLS.length).forEach(function (row) {                   // 끝까지 돈다(일치 위치로 시간 차이가 덜 나게)
    var lb = unq_(row[0]), rh = unq_(row[1]);
    if (!unq_(row[3]) && HASH_RE.test(rh) && LABEL_RE.test(lb) && safeEq_(h, rh) && !found) found = lb;
  });
  return found;
}
function adminKey_() {
  var k = String(props_().getProperty('ADMIN_KEY') || '').trim();
  return k.length >= 32 ? k : null;
}
function deny_() { return json_({ ok: false, code: 'forbidden' }); }

// =============================================================================== 입력 검사
function fail_(code, field) { var er = new Error(code); er.reqCode = code; er.reqField = field; throw er; }
// 여러 줄 글: NFC, 제어문자(줄바꿈·탭 빼고)·방향 바꿈 문자 지움, 앞뒤 공백 정리. 원문 길이도 본다(정리 전 2배 상한)
function cleanText_(x, max, field, required) {
  if (x === undefined || x === null) x = '';
  if (typeof x !== 'string' || x.length > max * 2) fail_('bad_request', field);
  var s = x.normalize('NFC').replace(/\r\n?/g, '\n').replace(/[\u0000-\u0008\u000B-\u001F\u007F​-‏‪-‮⁦-⁩﻿]/g, '').trim();
  if ((required && !s) || s.length > max) fail_('bad_request', field);
  return s;
}
// 한 줄 칸: 제어문자 모두 지움
function cleanLine_(x, max, field) {
  if (typeof x !== 'string' || x.length > max * 2) fail_('bad_request', field);
  var s = x.normalize('NFC').replace(/[\u0000-\u001F\u007F​-‏‪-‮⁦-⁩﻿]/g, '').trim();
  if (s.length > max) fail_('bad_request', field);
  return s;
}
// 상황 정보(FRContext): 아는 칸만, 한 줄 글, module은 HINT_RE, last_error_code는 짧은 코드만(메시지 본문 금지 — S17)
function context_(c) {
  if (c === undefined || c === null) return null;
  if (typeof c !== 'object' || Array.isArray(c)) fail_('bad_request', 'context');
  var out = {};
  Object.keys(c).forEach(function (k) { if (CONTEXT_KEYS.indexOf(k) < 0) fail_('bad_request', 'context'); });
  ['app_version', 'os', 'route'].forEach(function (k) {
    if (c[k] === undefined || c[k] === null) fail_('bad_request', 'context.' + k);
    out[k] = cleanLine_(c[k], LIMITS[k], 'context.' + k);
  });
  if (c.module !== undefined && c.module !== null) {
    if (typeof c.module !== 'string' || !HINT_RE.test(c.module)) fail_('bad_request', 'context.module');
    out.module = c.module;
  } else out.module = null;
  if (c.last_error_code !== undefined && c.last_error_code !== null) {
    if (typeof c.last_error_code !== 'string' || !ERR_CODE_RE.test(c.last_error_code)) fail_('bad_request', 'context.last_error_code');
    out.last_error_code = c.last_error_code;
  } else out.last_error_code = null;
  return out;
}
function idSet_(x, maxN, field) {
  if (!Array.isArray(x) || !x.length || x.length > maxN) fail_('bad_request', field);
  var s = {};
  x.forEach(function (id) {
    if (typeof id !== 'string' || !FRID_RE.test(id)) fail_('bad_request', field);
    s[id] = true;
  });
  return s;
}
function missing_(want, seen) { return Object.keys(want).filter(function (k) { return !seen[k]; }); }
// 전체 분당 접수 상한. add=false면 남았는지만 본다, add=true면 접수 한 건을 센다(잠금 안에서 부른다).
// 하루 상한·중복으로 거절된 시도까지 세면 토큰 하나로 모든 동료의 제출을 막을 수 있어 접수한 건만 센다
function perMinute_(now, add) {
  var cache = CacheService.getScriptCache();
  var k = 'rm:' + Math.floor(now.getTime() / 60000);
  var n = Number(cache.get(k) || 0);
  if (!add) return n < PER_MIN;
  cache.put(k, String(n + 1), 120);
  return true;
}
function locked_(fn) {
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(LOCK_MS)) return { ok: false, code: 'busy' };
  try { return fn(); } finally { lock.releaseLock(); }
}

// =============================================================================== 시트
function sheet_(name, cols, create) {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var sh = ss.getSheetByName(name);
  if (!sh && create) {
    sh = ss.insertSheet(name);
    sh.getRange(1, 1, sh.getMaxRows(), cols.length).setNumberFormat('@');  // 일반 텍스트: 날짜·숫자 자동 변환 막기
    sh.getRange(1, 1, 1, cols.length).setValues([cols]);
    sh.setFrozenRows(1);
  }
  return sh;
}
function readAll_(sh, width) {
  var n = sh.getLastRow() - 1;
  return n > 0 ? sh.getRange(2, 1, n, width).getValues() : [];
}
function count_() {
  var sh = sheet_(TAB_REQ, COLS, false);
  return sh ? Math.max(0, sh.getLastRow() - 1) : 0;
}
function ensureRows_(sh, row) {
  var max = sh.getMaxRows();
  if (row <= max) return;
  sh.insertRowsAfter(max, Math.max(500, row - max));
  sh.getRange(max + 1, 1, sh.getMaxRows() - max, sh.getMaxColumns()).setNumberFormat('@');
}
// 모든 칸은 neutral_을 거쳐 쓴다(주입 방지 — 3-3-8)
function writeRow_(sh, row, vals) {
  ensureRows_(sh, row);
  sh.getRange(row, 1, 1, vals.length).setValues([vals.map(neutral_)]);
}
function writeCells_(sh, row, col, vals) {
  sh.getRange(row, col, 1, vals.length).setValues([vals.map(neutral_)]);
}
// 수식 무력화(5단계 R5, app/textsafe.neutralize_formula와 같은 규칙): 탭·CR·LF로 시작하거나 앞 공백을 걷은 첫 글자가
// = + - @ ＝ ＋ － ＠ 이면 앞에 ' 를 붙인다. 이미 ' 로 시작하면 그대로
function neutral_(x) {
  if (x === undefined || x === null) return '';
  var s = String(x);
  if (!s || s.charAt(0) === "'") return s;
  if (/^[\t\r\n]/.test(s)) return "'" + s;
  var t = s.replace(/^\s+/, '');
  if (t && FORMULA_HEADS.indexOf(t.charAt(0)) >= 0) return "'" + s;
  return s;
}
// 시트에서 읽은 값. 글자 강제 ' 가 남아 있으면 뗀다(시트는 보통 떼서 돌려준다)
function unq_(x) {
  if (x instanceof Date) return x.toISOString();
  if (x === null || x === undefined) return '';
  return String(x).replace(/^'/, '');
}
function num_(x) { return Number(unq_(x)) || 0; }

// =============================================================================== 작은 도우미
function now_() { return new Date(); }
function has_(o, k) { return !!o && Object.prototype.hasOwnProperty.call(o, k); }
function props_() { return PropertiesService.getScriptProperties(); }
function parse_(s) { if (!s) return null; try { return JSON.parse(s); } catch (err) { return null; } }
function putJson_(k, o) {
  var s = JSON.stringify(o);
  if (u8len_(s) > PROP_MAX_BYTES) throw new Error('too_large');
  props_().setProperty(k, s);
}
function getNum_(k) { return Number(props_().getProperty(k) || 0) || 0; }
function setNum_(k, n) { props_().setProperty(k, String(n)); }
function propBytes_() {
  var all = props_().getProperties(), n = 0;
  Object.keys(all).forEach(function (k) { n += u8len_(k) + u8len_(all[k]); });
  return n;
}
function u8len_(s) {
  s = String(s); var n = 0;
  for (var i = 0; i < s.length; i++) {
    var c = s.charCodeAt(i);
    if (c < 0x80) n += 1; else if (c < 0x800) n += 2;
    else if (c >= 0xD800 && c <= 0xDBFF) { n += 4; i++; } else n += 3;
  }
  return n;
}
function str_(x) { return typeof x === 'string' ? x : (typeof x === 'number' ? String(x) : ''); }
function utf8_(s) { return Utilities.newBlob(String(s)).getBytes(); }
function b64u_(b) { return Utilities.base64EncodeWebSafe(b).replace(/=+$/, ''); }
function sha256hex_(s) {
  var b = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, utf8_(s));
  return b.map(function (x) { var h = ((x & 255) + 256).toString(16); return h.slice(-2); }).join('');
}
// 요청 번호 22자(FRID_RE). 첫 글자가 '-'면 시트에서 ' 가 붙으므로 다시 만든다. 이미 있는 번호와 겹치면 다시
function newId_(rows) {
  var used = {};
  rows.forEach(function (row) { used[unq_(row[0])] = true; });
  for (var i = 0; i < 16; i++) {
    var seed = Utilities.getUuid() + '|' + Date.now() + '|' + Math.random() + '|' + i;
    var r = b64u_(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, utf8_(seed))).slice(0, 22);
    if (r.charAt(0) !== '-' && !used[r]) return r;
  }
  throw new Error('id');
}
// 상수 시간 비교. 길이가 달라도 b의 길이만큼 돈다
function safeEq_(a, b) {
  a = String(a); b = String(b);
  if (!a.length || !b.length) return false;
  var d = a.length ^ b.length;
  for (var i = 0; i < b.length; i++) d |= a.charCodeAt(i % a.length) ^ b.charCodeAt(i);
  return d === 0;
}
function json_(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }
