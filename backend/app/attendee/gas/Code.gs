// uou-event-helper script_version: 2
/**
 * @OnlyCurrentDoc
 *
 * 행사도우미 참석자 페이지 — 참가 신청(a) · 전자서명(s, 현장 k) · 만족도 조사(v) · 행사 소개(i, 응답 없음).
 * docs/stage5-design.md 2장·4장·5장(R1~R19), docs/event-page-design.md 6장·부록 A. 이 파일에는 비밀값이 없다.
 *
 * 설치(사용자가 한 번): 시트 → 확장 프로그램 → Apps Script → 이 파일·Page.html·appsscript.json 붙여 넣기 →
 *   프로젝트 설정 → 스크립트 속성 ADMIN_KEY(앱이 만든 43자) → 배포 → 웹 앱(실행: 나, 액세스: 모든 사용자).
 *   삭제 기한 자동 삭제를 켜려면 편집기에서 installTrigger 함수를 한 번 실행한다(질문 9).
 * 시트·스크립트를 누구와도 공유하지 않는다(편집자 = ADMIN_KEY와 모든 응답을 보는 사람).
 *
 * 진입점
 *   doGet(e)          참석자 화면. e·p·t(공개 토큰) 또는 개인 서명 링크 r·x·v·s
 *   submit(payload)   화면이 google.script.run으로 부르는 유일한 제출 함수(안에서 토큰을 다시 본다)
 *   doPost(e)         로컬 앱 관리 요청. 본문 JSON {key, op, …}. 관리 열쇠는 본문에만(주소에 key가 오면 거부)
 *   purgeExpired()    매일 도는 시간 기반 트리거(삭제 기한 지난 행사 지우기)
 *   installTrigger()  편집기에서 한 번 실행(트리거 설치, 이미 있으면 그대로)
 *   그 밖의 함수는 이름 끝이 _ 라서 화면에서 부를 수 없다.
 */

var SCRIPT_VERSION = 2;
var CODE_SHA = 'e60162ef0c8a5e1310b878180750c99083ef8ff62662b3d72200d2654d3fc6cb';
var SCHEMA_VERSION = 1;
var CONFIG_FMT = 1;                               // op=config settings.fmt(로컬 attendee/config.CONFIG_FORMAT)
var APP = 'uou-event-helper';

var E_RE = /^p[A-Za-z0-9]{9}$/;                 // 페이지 묶음 id(contracts.PAGE_ID_RE)
var RID_RE = /^[A-Za-z0-9_-]{22}$/;             // 접수 번호(contracts.RID_RE, R19)
var REF_RE = /^a_[0-9a-f]{12}$/;                // 명단 Attendee.id(roster/store.new_attendee_id)
var HASH_RE = /^[0-9a-f]{64}$/;                 // 공개 토큰 SHA-256
var SID_RE = /^[A-Za-z0-9][A-Za-z0-9-]{7,63}$/; // 화면이 만든 제출 id('-'로 시작하지 않음)
var QID_APPLY_RE = /^q[1-5]$/;
var QID_SURVEY_RE = /^[st][0-9]{1,2}$/;          // contracts.SurveyQuestion.id(s1.., t1..)

var ACCESS = { a: 'apply', s: 'sign', k: 'sign', v: 'survey', i: 'info' };   // 주소 p → 페이지 종류
var TAB = { apply: 'a_', sign: 's_', survey: 'v_' };             // 응답을 받는 종류만(시트 탭). info는 탭이 없다
var PAGE_KINDS = ['apply', 'sign', 'survey', 'info'];            // config·close가 받는 종류(event-page-design 6-1)
var KIND_LABEL = { apply: '참가 신청', sign: '전자서명', survey: '만족도 조사', info: '안내' };
var EVENT_STATUSES = ['정상', '취소', '연기'];                    // 소개 페이지 행사 상태(contracts.EventStatus)
var APPLY_MODES = ['none', 'webapp', 'external'];
var HHMM_RE = /^([01][0-9]|2[0-3]):[0-5][0-9]$/;                 // 식순 시각(events/schema.ProgramItem)
var DATE_RE = /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/;
// I1·I2 글자 상한. contracts.EventPage*와 같은 값, 행사 사실(event.json)에서 온 칸은 웹 앱 쪽 상한(로컬이 넘기지 않게 자름)
var INFO_LIMITS = {
  kind_label: 20, co_host: 60, headline: 80, fee: 40, audience: 200, notice: 120, address: 100, url: 300, parking: 200,
  transit: 200, arrive_by: 40, bring: 200, link_name: 40, etc: 300, status_note: 80, apply_url: 500, apply_text: 200,
  intro: 1200, prog_title: 120, prog_section: 60, affiliation: 80, topic: 120, owner: 40
};
var INFO_MAX = { co_hosts: 5, notices: 5, links: 5, intro: 20, program: 40, talks: 40 };
var STATUSES = ['draft', 'test', 'open', 'closed'];
var LIMITS = { name: 40, affiliation: 80, position: 40, phone: 20, email: 100, car_plate: 12, short: 100, text: 1000, body: 200000 };
var SIG = { exportW: 600, exportH: 200, padMinW: 120, padMinH: 60, minW: 20, minH: 20, maxW: 1200, maxH: 600, maxChars: 45000 };
var PROP_MAX_BYTES = 8500;
var PROP_QUOTA = 500 * 1024;                      // 스크립트 속성 저장소 전체(구글 할당량 500KB)
var PROP_HEADROOM = 2048;                         // 제출 하나가 새로 쓸 수 있는 속성 크기의 넉넉한 위(pp·rt·카운터)
var RENDER_MIN_MS = 3000;
var RENDER_MAX_MS = 7200000;
var RESIGN_MAX = 3;
var EXPORT_DEFAULT = 100;
var EXPORT_MAX = 500;
var PURGE_RIDS_MAX = 1000;
var PREV_GRACE_H = 24;
var PREV_GRACE_MAX_H = 168;
var LOCK_MS = 15000;
var DEFAULT_MAX = 500;
var POST_MAX = 2000000;
var FORMULA_HEADS = '=+-@＝＋－＠';
var LABEL_SETS = {
  agree: ['전혀 그렇지 않다', '그렇지 않다', '보통이다', '그렇다', '매우 그렇다'],
  satisfy: ['매우 불만족', '불만족', '보통', '만족', '매우 만족']
};
var COLS = {
  apply: ['rid', 'seq', 'root', 'sid', 'at', 'test', 'supersedes', 'cancel', 'waitlist', 'wl_no', 'dedupe',
          'name', 'affiliation', 'position', 'phone', 'email', 'car_plate', 'attendance', 'sub_events',
          'q1', 'q2', 'q3', 'q4', 'q5',
          'consent_collect', 'consent_contact', 'consent_parking', 'consent_abroad', 'age14', 'consent_version'],
  sign: ['rid', 'seq', 'root', 'sid', 'at', 'test', 'supersedes', 'access', 'ref', 'link_v', 'dedupe',
         'name', 'affiliation', 'position', 'sig_png', 'sig_len', 'consent_abroad', 'age14', 'consent_version'],
  survey: ['rid', 'seq', 'sid', 'at', 'test', 'group', 'answers', 'consent_version']
};
// 소개 화면 맥락(부록 A-2): {kind:'info', p:'i', test, facts, label:'안내', info: I}. 판정(배지·버튼·띠)은 Page.html
// infoState 한 곳에서 하고 여기서는 원시 값만 넣는다(5-1). 안내만 화면은 행사명·문의처(facts)와 상태·종료 시각만 넣는다
function infoCtx_(v, now) {
  var ctx = { kind: 'info', p: 'i', test: v.test, facts: v.ev.facts, label: KIND_LABEL.info };
  var i1 = getJson_('i1:' + v.e) || {};
  if (v.ended) {
    // ends_at: 안내 문구를 고르는 데만 쓴다(행사가 끝난 뒤면 '종료', 끝나기 전에 닫았으면 '잠시 닫음')
    ctx.info = { ended: true, event_status: i1.event_status || '정상', kind_label: i1.kind_label || '', ends_at: i1.ends_at || i1.starts_at || '' };
    return ctx;
  }
  var i2 = getJson_('i2:' + v.e) || { v: 1, intro: [], program: [], talks: [] };
  var I = {};
  Object.keys(i1).forEach(function (k) { I[k] = i1[k]; });
  Object.keys(i2).forEach(function (k) { I[k] = i2[k]; });
  I.ended = false;
  I.apply_state = infoApplyState_(i1.apply, now);
  I.now = now.toISOString();
  ctx.info = I;
  return ctx;
}

// 소개 화면의 모집 상태(부록 A-2). 모집 연결이 없으면 null(외부 주소·신청 방법 줄은 화면이 mode로 고른다).
// 같은 웹 앱의 모집 설정 ev:<모집 e>를 실시간으로 읽는다. 설정을 읽지 못하면(마감 + 7일 삭제 뒤 등) i1의 창 사본으로
// 판정하고, 창이 지났거나 사본이 없으면 closed로 고정한다(신청 방법 줄로 넘어가지 않는다, 6-5)
function infoApplyState_(A, now) {
  if (!A || A.mode !== 'webapp' || !E_RE.test(str_(A.e))) return null;
  var ev = getJson_('ev:' + A.e);
  var page = ev && ev.pages && ev.pages.apply;
  if (page) return applyState_(ev, page, now);
  var w = A.window || {}, t = now.getTime();
  if (A.status === 'closed' || !w.to || isNaN(Date.parse(w.to)) || t > Date.parse(w.to)) return 'closed';
  if (A.status === 'draft' || A.status === 'test' || (w.from && t < Date.parse(w.from))) return 'before';
  return 'open';
}

// 국외 보관 고지 ⓐ 항목 — 저장 열 → 고지 항목(2-8). 시험이 저장 열과 대조한다
var ABROAD_ITEM = {
  name: '성명', affiliation: '소속', position: '직위', phone: '휴대전화', email: '이메일', car_plate: '차량번호',
  attendance: '참석 응답', sub_events: '부대행사 참석', q: '추가 문항 응답', sig_png: '서명 이미지', at: '제출 시각',
  consent: '동의 기록(동의 여부·문구 판)', group: '소속 구분', score: '점수', text: '주관식 응답'
};
var FIELD_LABEL = {
  name: '성명', affiliation: '소속', position: '직위', phone: '휴대전화', email: '이메일', car_plate: '차량번호',
  attendance: '참석 여부', sub_events: '부대행사', consent: '필수 동의', contact: '연락처', signature: '서명',
  group: '소속 구분', answers: '응답', request: '요청'
};

// =============================================================================== 참석자 화면
function doGet(e) {
  var now = now_();
  var p = (e && e.parameter) || {};
  try { expireOne_(now); } catch (err) { /* 게으른 만료 실패는 화면을 막지 않는다 */ }
  var v = access_(p, now);
  if (!v.ok) return errorPage_(v);
  if (v.kind === 'info' && v.ended) {                               // 안내만이 되면 i2(소개글·일정·발표)를 지운다(6-3, 게으르게)
    try { dropInfoBody_(v.e); } catch (err1) { /* 지우지 못해도 안내만 화면은 i2를 쓰지 않는다 */ }
  }
  var t = HtmlService.createTemplateFromFile('Page');
  t.ctxJson = JSON.stringify(publicCtx_(v, now)).replace(/</g, '\\u003c').replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029');
  return t.evaluate()
    .setTitle(v.ev.facts.title + ' — ' + KIND_LABEL[v.kind])
    .addMetaTag('viewport', 'width=device-width, initial-scale=1');
}

// =============================================================================== 제출(google.script.run)
function submit(payload) {
  var now = now_();
  try { expireOne_(now); } catch (err) { /* 무시 */ }
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return res_('invalid');
  var size;
  try { size = JSON.stringify(payload).length; } catch (err2) { return res_('invalid'); }
  if (size > LIMITS.body) return res_('invalid');
  var acc = payload.access;
  if (!acc || typeof acc !== 'object') return res_('invalid');
  var v = access_(acc, now);                                        // R1: 화면을 연 뒤에도 토큰·상태를 다시 본다
  if (!v.ok) return res_(v.code);
  if (v.kind === 'info') return res_('invalid');                    // 소개 페이지는 응답을 받지 않는다
  if (payload.kind !== v.kind) return res_('invalid');
  if (payload.hp) return { ok: true, code: 'ok', rid6: newRid_().slice(0, 6) };   // R8 꿀단지: 성공처럼 답하고 버린다
  var rc = renderCheck_(v, payload.rt, payload.rs, now);
  if (rc) return res_(rc);
  var sid = String(payload.sid || '');
  if (!SID_RE.test(sid)) return res_('invalid');
  var rec;
  try { rec = build_(v, payload); } catch (err3) {
    if (err3 && err3.inputField) return inputRes_(err3.inputField, err3.why);
    return res_('invalid');
  }
  if (!rate_(v, now)) { busyMark_(v); return res_('busy'); }
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(LOCK_MS)) { busyMark_(v); return res_('busy'); }   // R9: 반환값 확인, 실패면 아무것도 쓰지 않는다
  try {
    // 잠금을 기다리는 사이 purge(all)·삭제 기한 만료·마감이 끝났을 수 있다. 이 행사의 기한 지난 종류를 먼저 지우고
    // 잠금 안에서 접근을 다시 본다 — 지운 탭을 write_가 다시 만들어 기한 없이 남는 일을 막는다(2-9)
    var now2 = now_();                                               // 잠금을 기다린 시간만큼 시각도 다시 잰다
    try { expireEvent_(v.e, now2, 99, 'lazy'); } catch (err5) { /* 무시: 아래 access_가 기한을 다시 본다 */ }
    var v2 = access_(acc, now2);
    if (!v2.ok) return res_(v2.code);
    if (v2.kind !== v.kind) return res_('invalid');
    return write_(v2, rec, sid, String(payload.rs), now2);
  } finally {
    lock.releaseLock();
  }
}

// =============================================================================== 관리(로컬 앱)
function doPost(e) {
  var now = now_();
  if (e && e.parameter && Object.prototype.hasOwnProperty.call(e.parameter, 'key')) return json_({ ok: false, code: 'forbidden' });   // R3
  var raw = (e && e.postData && e.postData.contents) || '';
  if (typeof raw !== 'string' || raw.length > POST_MAX) return json_({ ok: false, code: 'forbidden' });
  var body;
  try { body = JSON.parse(raw); } catch (err) { return json_({ ok: false, code: 'forbidden' }); }
  if (!body || typeof body !== 'object' || Array.isArray(body)) return json_({ ok: false, code: 'forbidden' });
  var admin = adminKey_();                                          // R13: 비었거나 32자 미만이면 전부 거부
  if (!admin || typeof body.key !== 'string' || !safeEq_(body.key, admin)) return json_({ ok: false, code: 'forbidden' });
  try { expireOne_(now); } catch (err2) { /* 무시 */ }
  var out;
  try {
    switch (body.op) {
      case 'ping': out = opPing_(now); break;
      case 'config': out = opConfig_(body, now); break;
      case 'close': out = opClose_(body); break;
      case 'count': out = opCount_(body); break;
      case 'export': out = opExport_(body); break;
      case 'purge': out = opPurge_(body); break;
      case 'rotate': out = opRotate_(body, now); break;
      default: out = { ok: false, code: 'bad_op' };
    }
  } catch (err3) {
    out = { ok: false, code: (err3 && err3.adminCode) || 'error', field: (err3 && err3.adminField) || undefined };
  }
  return json_(out);
}

// =============================================================================== 트리거(질문 9)
function purgeExpired() {
  var now = now_();
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(LOCK_MS)) return 0;
  try {
    var n = 0;
    var all = props_().getProperties();
    Object.keys(all).forEach(function (k) {
      if (k.indexOf('ev:') !== 0) return;
      n += expireEvent_(k.slice(3), now, 99, 'expired');
    });
    return n;
  } finally { lock.releaseLock(); }
}

function installTrigger() {
  var have = ScriptApp.getProjectTriggers().filter(function (t) { return t.getHandlerFunction() === 'purgeExpired'; });
  if (have.length) return '이미 켜져 있습니다';
  ScriptApp.newTrigger('purgeExpired').timeBased().everyDays(1).atHour(3).create();
  return '켰습니다';
}

// =============================================================================== 접근 확인(R1·R3·R4·R6)
function access_(p, now) {
  if (!p || typeof p !== 'object') return deny_('invalid');
  if (Object.prototype.hasOwnProperty.call(p, 'key')) return deny_('invalid');                   // R3: 주소에 관리 열쇠
  var e = str_(p.e), pp = str_(p.p);
  if (!E_RE.test(e) || !Object.prototype.hasOwnProperty.call(ACCESS, pp)) return deny_('invalid');
  var ev = getJson_('ev:' + e);
  if (!ev || !ev.pages) return deny_('invalid');
  var kind = ACCESS[pp];
  var page = ev.pages[kind];
  if (!page) return deny_('invalid');
  var personal = false, ref = '', obj;
  if (pp === 's' && p.s !== undefined) {                                  // 개인 서명 링크
    ref = str_(p.r);
    var lv = str_(p.v), x = str_(p.x), sig = str_(p.s);
    if (!page.personal || !REF_RE.test(ref) || !/^[0-9]{1,4}$/.test(lv) || !/^[0-9a-z]{1,10}$/.test(x)) return deny_('invalid');
    var key = derive_('link', e, lv);
    if (!key || !safeEq_(sig, b64u_(hmac_(key, e + '|' + ref + '|' + x + '|' + lv)).slice(0, 22))) return deny_('invalid');
    if (Number(lv) !== Number(page.link_v)) return deny_('invalid');     // 판을 올리면 옛 판 링크는 무효
    if (now.getTime() / 60000 > parseInt(x, 36)) return deny_('expired', ev, page);
    if (page.link_exp && now.getTime() > Date.parse(page.link_exp)) return deny_('expired', ev, page);
    personal = true;
    obj = { e: e, p: pp, r: ref, x: x, v: lv, s: sig };
  } else {                                                                // 공개 토큰
    var tk = str_(p.t);
    if (tk.length < 16 || tk.length > 64) return deny_('invalid');
    var slot = (page.tokens || {})[pp];
    if (!slot || !tokenOk_(slot, sha256hex_(tk), now)) return deny_('invalid');
    if (pp === 's' && !page.shared) return deny_('invalid');
    if (pp === 'k' && !page.kiosk) return deny_('invalid');
    obj = { e: e, p: pp, t: tk };
  }
  if (kind === 'info') return infoAccess_(e, pp, ev, page, obj, now);
  var g = pageGate_(ev, kind, page, now);
  if (g === 'under14') return deny_('under14', ev, page);
  if (g === 'purged' || g === 'closed' || g === 'after') return deny_('closed', ev, page);
  if (g === 'draft' || g === 'before') return deny_('not_open', ev, page);
  if (g !== 'test' && g !== 'open') return deny_('invalid');
  return { ok: true, e: e, p: pp, kind: kind, ev: ev, page: page, personal: personal, ref: ref, access: obj, test: g === 'test' };
}

// 응답 받는 페이지의 상태 판정(access_·applyState_가 함께 쓴다, event-page-design 6-5). 판정 순서:
// 14세 미만(신청·서명) → 삭제 기한 → draft → closed → 모르는 상태 → test → 창 전 → 창 뒤 → open
//   돌려주는 값: under14 | purged | draft | closed | bad | test | before | after | open
function pageGate_(ev, kind, page, now) {
  if (ev.under14 && (kind === 'apply' || kind === 'sign')) return 'under14';
  // 삭제 기한이 지난 페이지는 상태와 무관하게 닫는다(게으른 만료·트리거가 아직 지우지 못했어도 새 값을 받지 않음, 2-9)
  if (page.purge_by && now.getTime() >= Date.parse(page.purge_by)) return 'purged';
  var st = page.status;
  if (st === 'draft') return 'draft';
  if (st === 'closed') return 'closed';
  if (st === 'test') return 'test';
  if (st !== 'open') return 'bad';
  if (page.from && now.getTime() < Date.parse(page.from)) return 'before';
  if (page.to && now.getTime() > Date.parse(page.to)) return 'after';
  return 'open';
}

// 모집 페이지의 신청 상태(부록 A-2): none | before | open | waitlist | full | closed.
// 모집 access_(pageGate_)와 같은 판정에 정원(유효 신청 수 valid:<e>:apply)을 더한다. publicCtx_의 정원 마감 안내와
// 소개 화면의 신청 버튼이 이 값을 쓴다. 'none'은 부르는 쪽이 모집 설정 자체가 없을 때만 쓴다
function applyState_(ev, page, now) {
  if (!ev || !page) return 'none';
  var g = pageGate_(ev, 'apply', page, now);
  if (g === 'draft' || g === 'test' || g === 'before') return 'before';
  if (g !== 'open') return 'closed';                                   // under14·purged·closed·after·bad
  var cap = Number(page.capacity) || 0;
  if (cap > 0 && getNum_('valid:' + ev.e + ':apply') >= cap) return page.on_full === 'waitlist' ? 'waitlist' : 'full';
  return 'open';
}

// 소개 페이지(p=i) 접근 판정(6-2). 토큰은 access_가 이미 봤다. 순서: 삭제 기한 지남·i1 없음 → 단일 오류(행사명 없음),
// draft → 단일 오류(올리기 전이라 주소가 없다), closed·visible_until 지남 → 안내만, test → 띠, open → 전체
function infoAccess_(e, pp, ev, page, obj, now) {
  if (page.purge_by && now.getTime() >= Date.parse(page.purge_by)) return deny_('invalid');
  if (!props_().getProperty('i1:' + e)) return deny_('invalid');
  var st = page.status;
  if (STATUSES.indexOf(st) < 0 || st === 'draft') return deny_('invalid');
  var ended = st === 'closed' || !!(page.visible_until && now.getTime() >= Date.parse(page.visible_until));
  return { ok: true, e: e, p: pp, kind: 'info', ev: ev, page: page, personal: false, ref: '', access: obj, test: !ended && st === 'test', ended: ended };
}

function tokenOk_(slot, h, now) {
  var ok = false;
  if (slot.h && safeEq_(h, slot.h)) ok = true;
  (slot.prev || []).forEach(function (pv) {
    if (pv && pv.h && Date.parse(pv.until) > now.getTime() && safeEq_(h, pv.h)) ok = true;
  });
  return ok;
}

function deny_(code, ev, page) {
  var d = { ok: false, code: code };
  if (ev && (code === 'not_open' || code === 'closed' || code === 'under14' || code === 'expired')) {
    d.title = ev.facts.title;
    d.contact = ev.facts.contact || '';
    d.window = (page && page.texts && page.texts.window) || '';
  }
  return d;
}

// 렌더 시각 서명(R8): rs = HMAC(K_render, e|p|rt), 3초 ≤ now − rt ≤ 2시간
function renderSig_(e, pp, rt) {
  var k = derive_('render', e);
  return k ? b64u_(hmac_(k, e + '|' + pp + '|' + rt)).slice(0, 22) : '';
}
// rt = '<렌더 시각 ms>.<무작위 8자>' — 같은 ms에 연 두 화면이 같은 (rt, rs)를 갖지 않게
function renderCheck_(v, rt, rs, now) {
  rt = str_(rt); rs = str_(rs);
  var m = /^([0-9]{10,16})\.[0-9a-z]{8}$/.exec(rt);
  if (!m || rs.length !== 22) return 'invalid';
  var want = renderSig_(v.e, v.p, rt);
  if (!want || !safeEq_(rs, want)) return 'invalid';
  var age = now.getTime() - Number(m[1]);
  if (age < -60000 || age > RENDER_MAX_MS) return 'stale';
  if (age < RENDER_MIN_MS) return 'too_fast';
  return '';
}

// =============================================================================== 입력 검사(4-4)
function build_(v, payload) {
  if (v.kind === 'apply') return buildApply_(v, payload);
  if (v.kind === 'sign') return buildSign_(v, payload);
  return buildSurvey_(v, payload);
}

function buildApply_(v, payload) {
  var page = v.page, f = obj_(payload.fields), c = obj_(payload.consent);
  var ask = page.ask || {};
  var r = { cancel: '0', waitlist: '0', wl_no: '', keys: [] };
  if (payload.cancel === true) {
    // 신청 취소: 성명 + 휴대전화 또는 이메일. 맞추기에만 쓰고 연락처는 저장하지 않는다
    if (c.abroad !== true || c.age14 !== true) throw inputErr_('consent', 'consent');
    r.name = clean_(f.name, LIMITS.name, 'name', { required: true, noAngle: true });
    var ph = phone_(f.phone), em = email_(f.email);
    if (!ph && !em) throw inputErr_('contact', 'required');
    r.keys = personKeys_(r.name, ph, em);
    r.cancel = '1';
    r.affiliation = ''; r.position = ''; r.phone = ''; r.email = ''; r.car_plate = '';
    r.attendance = ''; r.sub_events = ''; r.q = ['', '', '', '', ''];
    r.consent_collect = ''; r.consent_contact = ''; r.consent_parking = ''; r.consent_abroad = '1'; r.age14 = '1';
    return r;
  }
  if (c.collect !== true || c.abroad !== true || c.age14 !== true) throw inputErr_('consent', 'consent');
  var contact = c.contact === true, parkingOk = !!page.parking && ask.car !== false && c.parking === true;
  r.name = clean_(f.name, LIMITS.name, 'name', { required: true, noAngle: true });
  r.affiliation = clean_(f.affiliation, LIMITS.affiliation, 'affiliation', { required: true, noAngle: true });
  r.position = ask.position === false ? '' : clean_(f.position, LIMITS.position, 'position', { noAngle: true });
  // 연락 미동의면 전화·이메일을, 주차업체 미동의면 차량번호를 저장하지 않는다(4-4)
  r.phone = (contact && ask.phone !== false) ? phone_(f.phone) : '';
  r.email = (contact && ask.email !== false) ? email_(f.email) : '';
  r.car_plate = parkingOk ? clean_(f.car_plate, LIMITS.car_plate, 'car_plate', { noAngle: true }) : '';
  if (page.mode === 'rsvp') {
    var at = str_(f.attendance);
    if (at !== '참석' && at !== '불참') throw inputErr_('attendance', 'required');
    r.attendance = at;
  } else {
    r.attendance = '참석';
  }
  var subs = Array.isArray(f.sub_events) ? f.sub_events : [];
  if (subs.length > 3) throw inputErr_('sub_events', 'format');
  var allowed = page.sub_events || [];
  var picked = [];
  subs.forEach(function (s) {
    s = str_(s);
    if (allowed.indexOf(s) < 0) throw inputErr_('sub_events', 'format');
    if (picked.indexOf(s) < 0) picked.push(s);
  });
  r.sub_events = picked.length ? JSON.stringify(picked) : '';
  var qs = (getJson_('q:' + v.e + ':apply') || {}).questions || [];
  var ans = obj_(f.q);
  Object.keys(ans).forEach(function (k) { if (!qs.some(function (q) { return q.id === k; })) throw inputErr_('answers', 'format'); });
  r.q = ['', '', '', '', ''];
  qs.forEach(function (q) {
    var idx = Number(q.id.slice(1)) - 1;
    var a = ans[q.id], val = '';
    if (q.kind === 'choice') {
      if (a !== undefined && a !== null && a !== '') {
        if (q.options.indexOf(str_(a)) < 0) throw inputErr_('answers', 'format');
        val = str_(a);
      }
    } else if (q.kind === 'multi') {
      var arr = Array.isArray(a) ? a : [];
      if (arr.length > q.options.length) throw inputErr_('answers', 'format');
      var got = [];
      arr.forEach(function (x) {
        x = str_(x);
        if (q.options.indexOf(x) < 0) throw inputErr_('answers', 'format');
        if (got.indexOf(x) < 0) got.push(x);
      });
      val = got.length ? JSON.stringify(got) : '';
    } else {
      val = clean_(a, LIMITS.short, 'answers', {});
    }
    if (q.required && !val) throw inputErr_('answers', 'required');
    r.q[idx] = val;
  });
  r.consent_collect = '1';
  r.consent_contact = contact ? '1' : '0';
  r.consent_parking = page.parking ? (c.parking === true ? '1' : '0') : '';
  r.consent_abroad = '1';
  r.age14 = '1';
  // 같은 사람: 이름 + 전화, 이름 + 이메일(둘 다 비면 판정하지 않음 — 이름 + 소속만으로는 바꾸지 않는다, 질문 21).
  // 연락 미동의라 전화·이메일을 저장하지 않아도, 적었으면 맞추기 키(HMAC)는 만든다 — 그래야 그 사람이 나중에
  // [신청 취소]·고침을 할 수 있다(값 자체는 저장하지 않음, 취소 칸과 같은 방식)
  var kph = ask.phone !== false ? phone_(f.phone) : '', kem = ask.email !== false ? email_(f.email) : '';
  r.keys = personKeys_(r.name, kph, kem);
  return r;
}

function buildSign_(v, payload) {
  var f = obj_(payload.fields), c = obj_(payload.consent);
  if (c.abroad !== true || c.age14 !== true) throw inputErr_('consent', 'consent');   // 수집은 고지 근거(2-8)
  var r = {};
  r.name = clean_(f.name, LIMITS.name, 'name', { required: true, noAngle: true });
  r.affiliation = clean_(f.affiliation, LIMITS.affiliation, 'affiliation', { required: !v.personal, noAngle: true });
  r.position = clean_(f.position, LIMITS.position, 'position', { noAngle: true });
  r.sig_png = checkSignature_(payload.signature);
  r.access = v.personal ? 'personal' : (v.p === 'k' ? 'kiosk' : 'shared');
  r.ref = v.personal ? v.ref : '';
  r.link_v = v.personal ? String(v.page.link_v) : '';
  r.consent_abroad = '1';
  r.age14 = '1';
  r.keys = v.personal ? ['r|' + v.ref] : ['n|' + normName_(r.name) + '|a|' + normName_(r.affiliation)];
  return r;
}

function buildSurvey_(v, payload) {
  var f = obj_(payload.fields);
  var qs = (getJson_('q:' + v.e + ':survey') || {}).questions || [];
  var groups = v.page.groups || [];
  var g = str_(f.group);
  if (g && groups.indexOf(g) < 0) throw inputErr_('group', 'format');
  var a = obj_(f.answers), out = {};
  var known = {};
  qs.forEach(function (q) { known[q.id] = q; if (q.low_reason) known['why_' + q.id] = { id: 'why_' + q.id, kind: 'why', of: q.id }; });
  Object.keys(a).forEach(function (k) { if (!known[k]) throw inputErr_('answers', 'format'); });
  qs.forEach(function (q) {
    var x = a[q.id];
    if (q.kind === 'scale5') {
      if (typeof x !== 'number' || [1, 2, 3, 4, 5].indexOf(x) < 0) throw inputErr_('answers', 'required');
      out[q.id] = x;
    } else if (q.kind === 'choice') {
      if (x !== undefined && x !== null && x !== '') {
        if ((q.options || []).indexOf(str_(x)) < 0) throw inputErr_('answers', 'format');
        out[q.id] = str_(x);
      }
    } else {
      var t = clean_(x, LIMITS.text, 'answers', { multiline: true });
      if (t) out[q.id] = t;
    }
    if (q.low_reason && a['why_' + q.id] !== undefined) {
      var why = clean_(a['why_' + q.id], LIMITS.text, 'answers', { multiline: true });
      if (why && typeof out[q.id] === 'number' && out[q.id] <= 2) out['why_' + q.id] = why;
    }
  });
  return { group: g, answers: JSON.stringify(out), keys: [] };
}

function personKeys_(name, phone, email) {
  var n = normName_(name), keys = [];
  if (phone) keys.push('n|' + n + '|p|' + phone.replace(/[^0-9]/g, ''));
  if (email) keys.push('n|' + n + '|m|' + email.toLowerCase());
  return keys;
}
function normName_(s) { return String(s || '').normalize('NFC').replace(/[\s·・.\-()]/g, '').toLowerCase(); }

function phone_(x) {
  var s = clean_(x, LIMITS.phone, 'phone', {});
  if (s && !/^[0-9][0-9-]{6,19}$/.test(s)) throw inputErr_('phone', 'format');
  return s;
}
function email_(x) {
  var s = clean_(x, LIMITS.email, 'email', {});
  if (s && !/^[^\s@<>"',;]+@[^\s@<>"',;]+\.[^\s@<>"',;]+$/.test(s)) throw inputErr_('email', 'format');
  return s;
}

// 글자 정리: NFC, 양방향 제어 문자·제어 문자 제거, 길이(4-4). 성명·소속·직위는 < > 거부
function clean_(x, max, field, opt) {
  opt = opt || {};
  if (x !== undefined && x !== null && typeof x !== 'string' && typeof x !== 'number') throw inputErr_(field, 'format');
  var s = String(x === undefined || x === null ? '' : x).normalize('NFC').replace(/[‪-‮⁦-⁩]/g, '');
  if (opt.multiline) s = s.replace(/\r\n?/g, '\n').replace(/[\u0000-\u0009\u000B-\u001F\u007F]/g, '');
  else s = s.replace(/[\u0000-\u001F\u007F]/g, '');
  s = s.trim();
  if (opt.required && !s) throw inputErr_(field, 'required');
  if (s.length > max) throw inputErr_(field, 'length');
  if (opt.noAngle && /[<>]/.test(s)) throw inputErr_(field, 'format');
  return s;
}

// 서명 PNG(4-4): 접두·base64·PNG 시그니처·첫 청크 IHDR·치수 20~1200 × 20~600·45,000자
function checkSignature_(d) {
  if (typeof d !== 'string') throw inputErr_('signature', 'format');
  var pre = 'data:image/png;base64,';
  if (d.indexOf(pre) !== 0) throw inputErr_('signature', 'format');
  if (d.length > SIG.maxChars) throw inputErr_('signature', 'length');
  var b64 = d.slice(pre.length);
  if (!/^[A-Za-z0-9+/]+={0,2}$/.test(b64) || b64.length % 4 !== 0) throw inputErr_('signature', 'format');
  var b = Utilities.base64Decode(b64);
  var sig = [137, 80, 78, 71, 13, 10, 26, 10];
  if (b.length < 33) throw inputErr_('signature', 'format');
  for (var i = 0; i < 8; i++) if ((b[i] & 255) !== sig[i]) throw inputErr_('signature', 'format');
  if (u32_(b, 8) !== 13 || String.fromCharCode(b[12] & 255, b[13] & 255, b[14] & 255, b[15] & 255) !== 'IHDR') throw inputErr_('signature', 'format');
  var w = u32_(b, 16), h = u32_(b, 20);
  if (!(w >= SIG.minW && h >= SIG.minH && w <= SIG.maxW && h <= SIG.maxH)) throw inputErr_('signature', 'size');
  // 청크 구조: 길이가 맞고 IEND로 끝나며 뒤에 바이트가 없고, 글자 청크(tEXt·zTXt·iTXt)가 없어야 한다.
  // 캔버스가 붙이는 보조 청크(sRGB·gAMA·pHYs 등)는 받고, 로컬이 허용 청크만 남겨 다시 쓴다(6-5)
  var off = 8, n = 0, ended = false;
  while (off + 12 <= b.length && n < 64) {
    var len = u32_(b, off);
    var type = String.fromCharCode(b[off + 4] & 255, b[off + 5] & 255, b[off + 6] & 255, b[off + 7] & 255);
    if (!/^[A-Za-z]{4}$/.test(type) || off + 12 + len > b.length) throw inputErr_('signature', 'format');
    if (type === 'tEXt' || type === 'zTXt' || type === 'iTXt') throw inputErr_('signature', 'format');
    off += 12 + len; n++;
    if (type === 'IEND') { ended = true; break; }
  }
  if (!ended || off !== b.length) throw inputErr_('signature', 'format');
  return d;
}
function u32_(b, o) { return (((b[o] & 255) << 24) >>> 0) + ((b[o + 1] & 255) << 16) + ((b[o + 2] & 255) << 8) + (b[o + 3] & 255); }

function inputErr_(field, why) { var er = new Error('input'); er.inputField = field; er.why = why; return er; }

// =============================================================================== 쓰기(잠금 안)
function write_(v, rec, sid, rs, now) {
  var e = v.e, kind = v.kind, page = v.page;
  var sh = sheet_(e, kind, true);
  var cols = COLS[kind];
  var n = sh.getLastRow() - 1;
  if (n > 0) {                                                       // 같은 sid 재전송 → 처음 응답(행 안 늘어남)
    var sids = sh.getRange(2, cols.indexOf('sid') + 1, n, 1).getValues();
    for (var i = 0; i < n; i++) {
      if (String(sids[i][0]) === sid) {
        var rid0 = String(sh.getRange(2 + i, 1, 1, 1).getValues()[0][0]);
        return { ok: true, code: 'resent', rid6: rid0.replace(/^'/, '').slice(0, 6) };
      }
    }
  }
  var cache = CacheService.getScriptCache();
  if (cache.get('ru:' + rs)) return res_('stale');                  // 한 번 쓴 (rt, rs)는 다시 받지 않는다(최선 노력)
  var rid = newRid_();
  var root = rid, supersedes = '', person = null, state = '', wlNo = '';
  var keys = v.test ? [] : rec.keys.map(function (k) { return dedupe_(e, k); });
  if (keys.length) {
    for (var j = 0; j < keys.length && !person; j++) {
      var rt = props_().getProperty('rt:' + e + ':' + kind + ':' + keys[j]);
      if (rt) { var pp = getJson_('pp:' + e + ':' + kind + ':' + rt); if (pp) { person = pp; root = rt; } }
    }
  }
  if (person) supersedes = person.l || '';
  var cntKey = 'cnt:' + e + ':' + kind;
  var max = Number(page.max) || DEFAULT_MAX;
  var countIt = !v.test;
  var resp = { ok: true, code: 'ok' };
  var after = [];                                                    // 행을 쓴 뒤에만 바꾸는 카운터

  if (kind === 'apply') {
    var validKey = 'valid:' + e + ':apply', wlKey = 'wl:' + e + ':apply';
    var cap = Number(page.capacity) || 0, valid = getNum_(validKey);
    var want = rec.cancel === '1' ? 'c' : (rec.attendance === '불참' ? 'n' : 'v');
    var st = person ? person.s : '';
    state = want;
    if (!v.test) {
      var full = cap > 0 && valid >= cap;
      if (want !== 'c' && full && page.on_full !== 'waitlist') return res_('full');   // 정원 자동 마감: 새 신청·고침 모두 같은 답
      if (want === 'v') {
        // 대기 중인 사람의 고침은 새 사람과 똑같이 다룬다(자리가 있으면 유효, 없으면 새 순번) — 같은 순번을 돌려주면
        // 이름 + 전화로 특정인의 대기 여부·순번이 드러난다(R10)
        if (st === 'v') state = 'v';
        else if (full) { state = 'w'; wlNo = ''; }
        else state = 'v';
      }
    }
    if (countIt && getNum_(cntKey) >= max) return res_('full');
    if (!v.test && state === 'w' && !wlNo) { wlNo = String(getNum_(wlKey) + 1); after.push([wlKey, Number(wlNo)]); }
    rec.waitlist = state === 'w' ? '1' : '0';
    rec.wl_no = state === 'w' ? wlNo : '';
    if (state === 'w') { resp.code = 'waitlist'; resp.wl_no = Number(wlNo); }
    if (!v.test) {                                                   // 유효 신청 수: 행 삭제(purge)와 무관(3-1)
      if (st === 'v' && state !== 'v') after.push([validKey, Math.max(0, valid - 1)]);
      if (st !== 'v' && state === 'v') after.push([validKey, valid + 1]);
    }
  } else if (kind === 'sign') {
    // 건수 상한에 닿으면 재서명도 새 사람과 같은 답(full) — 다르면 이름 + 소속으로 서명 여부가 드러난다(R10)
    if (!v.test && getNum_(cntKey) >= max) return res_('full');
    // 재서명은 RESIGN_MAX번째까지 건수 상한에 세지 않는다(분당 상한은 셈). 그 뒤로도 버리지 않고 쓰되 건수에 센다 —
    // 남이 같은 이름·소속으로 먼저 3번 서명해 당사자의 서명을 막는 일을 없앤다(건수 상한이 전체 행 수를 묶음)
    if (person && (person.n || 1) < RESIGN_MAX) countIt = false;
  } else {
    if (countIt && getNum_(cntKey) >= max) return res_('full');
  }

  // 스크립트 속성 저장소(500KB)가 거의 찼으면 아무것도 쓰지 않는다 — 행만 쓰고 속성에서 실패하면 참석자는 실패를
  // 받는데 행은 남는다
  if (propBytes_() + PROP_HEADROOM > PROP_QUOTA) { quotaMark_(); return res_('unavailable'); }
  var seqKey = 'seq:' + e + ':' + kind;
  var seq = getNum_(seqKey) + 1;
  var rowObj = {
    rid: rid, seq: String(seq), root: root, sid: sid, at: now.toISOString(), test: v.test ? '1' : '0',
    supersedes: supersedes, dedupe: keys.join(' '), consent_version: page.consent_version || ''
  };
  Object.keys(rec).forEach(function (k) { if (k !== 'keys' && k !== 'q') rowObj[k] = rec[k]; });
  if (kind === 'apply') for (var qi = 0; qi < 5; qi++) rowObj['q' + (qi + 1)] = rec.q[qi];
  if (kind === 'sign') rowObj.sig_len = String(rec.sig_png.length);
  var row = cols.map(function (c) { return neutral_(rowObj[c] === undefined ? '' : rowObj[c]); });   // R5
  ensureRows_(sh, n + 2);
  sh.getRange(n + 2, 1, 1, cols.length).setValues([row]);
  SpreadsheetApp.flush();

  setNum_(seqKey, seq);
  if (countIt) setNum_(cntKey, getNum_(cntKey) + 1);
  after.forEach(function (kv) { setNum_(kv[0], kv[1]); });
  // 맞는 사람이 없는 취소는 사람 상태를 남기지 않는다(따라갈 신청이 없음 — 속성 저장소를 아낀다)
  if (keys.length && !(kind === 'apply' && rec.cancel === '1' && !person)) {
    var np = person || { s: '', w: 0, n: 0 };
    np.l = rid;
    if (kind === 'apply') { np.s = state; np.w = state === 'w' ? Number(wlNo) : (np.w || 0); }
    np.n = (person ? (person.n || 1) : 0) + 1;
    putJson_('pp:' + e + ':' + kind + ':' + root, np);
    keys.forEach(function (k) { props_().setProperty('rt:' + e + ':' + kind + ':' + k, root); });
  }
  cache.put('ru:' + rs, '1', 21600);
  resp.rid6 = rid.slice(0, 6);
  resp.next = nextRender_(v, now);
  return resp;
}

function nextRender_(v, now) {
  var nonce = '';
  while (nonce.length < 8) nonce += Math.floor(Math.random() * 36).toString(36);
  var rt = String(now.getTime()) + '.' + nonce;
  return { rt: rt, rs: renderSig_(v.e, v.p, rt) };
}

// 분당 상한(R7): 캐시 카운터(지워지면 느슨해지는 쪽으로만 틀린다)
function rate_(v, now) {
  var cache = CacheService.getScriptCache();
  var k = 'rl:' + v.e + ':' + Math.floor(now.getTime() / 60000);
  var n = Number(cache.get(k) || 0) + 1;
  cache.put(k, String(n), 120);
  var lim = Number(v.ev.rate_per_min) || 60;
  return n <= lim;
}
function busyMark_(v) {
  try {
    var cache = CacheService.getScriptCache();
    var k = 'bz:' + v.e + ':' + v.kind;
    cache.put(k, String(Number(cache.get(k) || 0) + 1), 21600);
  } catch (err) { /* 무시 */ }
}

// =============================================================================== 관리 요청
function opPing_(now) {
  var pageVersion = null, pageSha = null;
  try {
    var content = HtmlService.createHtmlOutputFromFile('Page').getContent();
    var m = /page_version:\s*(\d+)/.exec(String(content).split('\n')[0]);
    pageVersion = m ? Number(m[1]) : null;
    pageSha = sha256hex_(content);
  } catch (err) { /* Page.html이 없거나 읽지 못함 */ }
  var trig = null;
  try {
    trig = ScriptApp.getProjectTriggers().some(function (t) { return t.getHandlerFunction() === 'purgeExpired'; });
  } catch (err2) { trig = null; }
  var expired = {};
  var all = props_().getProperties();
  Object.keys(all).forEach(function (k) {
    if (k.indexOf('log:') !== 0) return;
    var lg = parse_(all[k]);
    if (lg) expired[k.slice(4)] = lg.at;
  });
  var pq = false;
  try { pq = !!CacheService.getScriptCache().get('pq'); } catch (err3) { pq = false; }
  return {
    ok: true, app: APP, script_version: SCRIPT_VERSION, code_sha: CODE_SHA, page_version: pageVersion, page_sha: pageSha,
    schema_version: SCHEMA_VERSION, config_fmt: CONFIG_FMT, tz: Session.getScriptTimeZone(), trigger: trig, now: now.toISOString(), expired: expired,
    prop_bytes: propBytes_(), prop_quota: PROP_QUOTA, prop_full: pq
  };
}

// op=config 본문(로컬 app/attendee/config.build_page_config):
//   {e, page: 'apply'|'sign'|'survey', status, settings: {fmt: 1, kind, facts, window, window_text?, max, rate, purge_by,
//    under14, last_seq?, tokens, prev, consent, apply|sign|survey}, questions}
//   소개(event-page-design 부록 A-1): {e, page: 'info', status, settings: {fmt: 1, kind: 'info', facts, purge_by,
//    visible_until, tokens: {i}, prev, rate}, info: {i1, i2}} → ev.pages.info · ev.facts · i1:<e> · i2:<e>
function opConfig_(b, now) {
  var S = obj_(b.settings);
  if (Number(S.fmt) !== CONFIG_FMT) return { ok: false, code: 'version', script_version: SCRIPT_VERSION, config_fmt: CONFIG_FMT };
  var e = str_(b.e), kind = str_(b.page);
  if (!E_RE.test(e)) return { ok: false, code: 'bad_request', field: 'e' };
  if (PAGE_KINDS.indexOf(kind) < 0 || (S.kind !== undefined && S.kind !== kind)) return { ok: false, code: 'bad_request', field: 'page' };
  var facts = obj_(S.facts), win = obj_(S.window), cs = obj_(S.consent);
  var F = {
    title: adminText_(facts.title, 120, 'settings.facts.title', true), when: adminText_(facts.when, 80, 'settings.facts.when'),
    venue: adminText_(facts.venue, 80, 'settings.facts.venue'), organizer: adminText_(facts.dept, 60, 'settings.facts.dept', true),
    contact: adminText_(facts.contact, 120, 'settings.facts.contact', true)
  };
  var status = str_(b.status);
  if (STATUSES.indexOf(status) < 0) adminFail_('status');
  var page, want, qOut = null, infoOut = null, lastSeq = 0;
  if (kind === 'info') {
    page = {
      status: status, purge_by: adminIso_(S.purge_by, 'settings.purge_by', true),
      visible_until: adminIso_(S.visible_until, 'settings.visible_until', true),
      texts: { window: '' }, tokens: {}
    };
    if (Date.parse(page.visible_until) > Date.parse(page.purge_by)) adminFail_('settings.visible_until');
    var IN = obj_(b.info);
    infoOut = { i1: infoI1_(IN.i1), i2: infoI2_(IN.i2) };
    want = ['i'];
  } else {
    page = {
      status: status,
      from: adminIso_(win.from, 'settings.window.from', false), to: adminIso_(win.to, 'settings.window.to', false),
      purge_by: adminIso_(S.purge_by, 'settings.purge_by', true),
      max: adminInt_(S.max, 1, 100000, 'settings.max', DEFAULT_MAX),
      consent_version: adminText_(cs.version, 16, 'settings.consent.version'),
      texts: {
        window: adminText_(S.window_text, 120, 'settings.window_text') || windowText_(win.from, win.to),
        purge_by: adminText_(cs.purge_by_text, 60, 'settings.consent.purge_by_text') || dateText_(S.purge_by)
      },
      tokens: {}
    };
    lastSeq = adminInt_(S.last_seq, 0, 100000000, 'settings.last_seq', 0);
    want = kind === 'apply' ? ['a'] : (kind === 'survey' ? ['v'] : []);
    var sub = obj_(S[kind]);
    if (kind === 'apply') {
      page.mode = sub.mode === 'rsvp' ? 'rsvp' : 'apply';
      page.intro = adminText_(sub.intro, 200, 'settings.apply.intro');
      page.capacity = sub.capacity === null || sub.capacity === undefined ? 0 : adminInt_(sub.capacity, 1, 100000, 'settings.apply.capacity', 0);
      page.on_full = sub.on_full === 'waitlist' ? 'waitlist' : 'close';
      var ask = obj_(sub.ask);
      page.ask = { position: ask.position !== false, phone: ask.phone !== false, email: ask.email !== false, car: ask.car !== false };
      page.parking = sub.parking === true;
      page.sub_events = adminList_(sub.sub_events, 3, 30, 'settings.apply.sub_events');
      // 수집·연락·주차 동의의 보유 기간 문구(빠지면 3단계 파기 기본값 문구, 2-9 '기한')
      page.consent = {
        collect_until: adminText_(cs.collect_until, 80, 'settings.consent.collect_until') || '행사 정산 완료 후 5일 이내 파기(늦어도 행사 후 19일)',
        contact_until: adminText_(cs.contact_until, 80, 'settings.consent.contact_until') || '행사 종료 후 5일 이내 파기',
        parking_recipient: adminText_(cs.parking_recipient, 60, 'settings.consent.parking_recipient') || '교내 주차 관리 업체',
        parking_until: adminText_(cs.parking_until, 80, 'settings.consent.parking_until') || '행사 종료 후 5일 이내 파기'
      };
      qOut = { questions: applyQuestions_(b.questions) };
    } else if (kind === 'sign') {
      page.shared = sub.shared !== false;
      page.personal = sub.personal === true;
      page.kiosk = sub.kiosk === true;
      page.link_v = adminInt_(sub.link_v, 1, 9999, 'settings.sign.link_v', 1);
      page.link_exp = adminIso_(sub.link_exp, 'settings.sign.link_exp', false);
      page.kiosk_idle_sec = adminInt_(sub.kiosk_idle, 60, 600, 'settings.sign.kiosk_idle', 120);
      if (page.shared) want.push('s');
      if (page.kiosk) want.push('k');
      if (!page.shared && !page.kiosk && !page.personal) adminFail_('settings.sign');
    } else {
      page.groups = adminList_(sub.groups, 10, 20, 'settings.survey.groups');
      page.label_set = sub.label_set === 'satisfy' ? 'satisfy' : 'agree';
      qOut = { questions: surveyQuestions_(b.questions) };
    }
  }
  var toks = obj_(S.tokens);
  want.forEach(function (a) {
    var h = str_(toks[a]);
    if (!HASH_RE.test(h)) adminFail_('settings.tokens.' + a);
    page.tokens[a] = { h: h, prev: [] };
  });
  // 회전 유예 중인 옛 토큰(로컬 PageCommon.prev_tokens): [{p, h, until}] — 지금부터 최대 7일까지만 받는다
  var prevIn = S.prev === undefined || S.prev === null ? [] : S.prev;
  if (!Array.isArray(prevIn) || prevIn.length > 8) adminFail_('settings.prev');
  var prevAdd = [];
  prevIn.forEach(function (pv) {
    pv = obj_(pv);
    var pa = str_(pv.p), ph = str_(pv.h), until = adminIso_(pv.until, 'settings.prev.until', true);
    if (!page.tokens[pa] || !HASH_RE.test(ph)) adminFail_('settings.prev');
    if (Date.parse(until) > now.getTime() + PREV_GRACE_MAX_H * 3600000) adminFail_('settings.prev.until');
    if (Date.parse(until) > now.getTime() && ph !== page.tokens[pa].h) prevAdd.push([pa, { h: ph, until: until }]);
  });
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(LOCK_MS)) return { ok: false, code: 'busy' };
  try {
    var ev = getJson_('ev:' + e) || { fmt: CONFIG_FMT, e: e, pages: {} };
    var old = ev.pages[kind];
    Object.keys(page.tokens).forEach(function (a) {                  // rotate로 받은 유예 중인 옛 토큰은 남긴다
      var o = old && old.tokens && old.tokens[a];
      var prev = ((o && o.prev) || []).filter(function (pv) { return Date.parse(pv.until) > now.getTime() && pv.h !== page.tokens[a].h; });
      prevAdd.forEach(function (x) {
        if (x[0] !== a) return;
        prev = prev.filter(function (pv) { return pv.h !== x[1].h; });
        prev.push(x[1]);
      });
      page.tokens[a].prev = prev;
    });
    ev.facts = F;
    ev.rate_per_min = adminInt_(S.rate, 1, 600, 'settings.rate', 60);
    if (kind === 'info') {
      if (ev.under14 === undefined) ev.under14 = false;               // 소개는 행사 단위 14세 값을 바꾸지 않는다
      ev.pages.info = page;
      return writeInfo_(e, ev, infoOut, status);
    }
    ev.under14 = S.under14 === true;
    ev.google_contact = adminText_(cs.google_contact, 200, 'settings.consent.google_contact');
    ev.pages[kind] = page;
    var evS = JSON.stringify(ev), qS = qOut ? JSON.stringify(qOut) : null;
    var evB = bytes_(evS), qB = qS ? bytes_(qS) : 0;
    if (evB > PROP_MAX_BYTES) return { ok: false, code: 'too_large', prop: 'ev', bytes: evB, max: PROP_MAX_BYTES };
    if (qB > PROP_MAX_BYTES) return { ok: false, code: 'too_large', prop: 'q', bytes: qB, max: PROP_MAX_BYTES };
    if (propBytes_() + evB + qB + PROP_HEADROOM > PROP_QUOTA) { quotaMark_(); return { ok: false, code: 'quota' }; }
    props_().setProperty('ev:' + e, evS);
    if (qS) props_().setProperty('q:' + e + ':' + kind, qS);
    var seqKey = 'seq:' + e + ':' + kind;
    if (getNum_(seqKey) < lastSeq) setNum_(seqKey, lastSeq);         // 모두 지운 뒤 다시 올려도 커서가 뒤로 가지 않게
    return { ok: true, e: e, page: kind, status: status, bytes: { ev: evB, q: qB } };
  } finally { lock.releaseLock(); }
}

// 잠금 안에서 부른다. ev·i1·i2를 각각 8,500바이트 이하로, 전체 할당(500KB)은 같은 행사의 옛 값을 빼고 잰다.
// 닫힌 채로 올리면(closed) i2는 쓰지 않고 지운다(안내만 화면은 ev.facts만 쓴다, 6-3)
function writeInfo_(e, ev, infoOut, status) {
  var evS = JSON.stringify(ev), i1S = JSON.stringify(infoOut.i1), i2S = status === 'closed' ? null : JSON.stringify(infoOut.i2);
  var sizes = { ev: bytes_(evS), i1: bytes_(i1S), i2: i2S ? bytes_(i2S) : 0 };
  var names = ['ev', 'i1', 'i2'];
  for (var i = 0; i < names.length; i++) {
    if (sizes[names[i]] > PROP_MAX_BYTES) return { ok: false, code: 'too_large', prop: names[i], bytes: sizes[names[i]], max: PROP_MAX_BYTES };
  }
  var oldB = 0;
  names.forEach(function (n) {
    var k = n + ':' + e, v = props_().getProperty(k);
    if (v !== null && v !== undefined) oldB += u8len_(k) + u8len_(v);
  });
  var newB = u8len_('ev:' + e) + sizes.ev + u8len_('i1:' + e) + sizes.i1 + (i2S ? u8len_('i2:' + e) + sizes.i2 : 0);
  if (propBytes_() - oldB + newB + PROP_HEADROOM > PROP_QUOTA) { quotaMark_(); return { ok: false, code: 'quota' }; }
  props_().setProperty('ev:' + e, evS);
  props_().setProperty('i1:' + e, i1S);
  if (i2S) props_().setProperty('i2:' + e, i2S); else props_().deleteProperty('i2:' + e);
  return { ok: true, e: e, page: 'info', status: status, bytes: sizes };
}

// ---- 소개 화면 내용 검사(부록 A-1). 모양이 다르면 bad_request(field = 칸 경로)
function infoUrl_(x, max, field, required) {
  var u = adminText_(x, max, field, required);
  if (u && (!/^https:\/\/[^\s<>"']+$/.test(u))) adminFail_(field);   // https만(javascript:·data:·http: 거부)
  return u;
}
function infoMultiline_(x, max, field) {
  if (x === undefined || x === null) x = '';
  if (typeof x !== 'string') adminFail_(field);
  var s = x.normalize('NFC').replace(/\r\n?/g, '\n').replace(/[\u0000-\u0009\u000B-\u001F\u007F‪-‮⁦-⁩]/g, '').trim();
  if (s.length > max) adminFail_(field);
  return s;
}
function infoArr_(x, max, field) {
  if (x === undefined || x === null) return [];
  if (!Array.isArray(x) || x.length > max) adminFail_(field);
  return x;
}
function infoCount_(x, field) {
  if (x === undefined || x === null) return null;
  return adminInt_(x, 0, 100000, field, null);
}
function infoHhmm_(x, field, required) {
  var t = adminText_(x, 5, field, required);
  if (t && !HHMM_RE.test(t)) adminFail_(field);
  return t;
}

function infoI1_(x) {
  if (!x || typeof x !== 'object' || Array.isArray(x)) adminFail_('info.i1');
  if (x.v !== 1) adminFail_('info.i1.v');
  var L = INFO_LIMITS;
  var starts = adminIso_(x.starts_at, 'info.i1.starts_at', true);
  var ends = adminIso_(x.ends_at, 'info.i1.ends_at', false) || starts;
  if (Date.parse(ends) < Date.parse(starts)) adminFail_('info.i1.ends_at');
  var aud = obj_(x.audience), d = obj_(x.directions), ap = obj_(x.apply), aw = obj_(ap.window);
  var es = str_(x.event_status || '정상');
  if (EVENT_STATUSES.indexOf(es) < 0) adminFail_('info.i1.event_status');
  var mode = str_(ap.mode || 'none');
  if (APPLY_MODES.indexOf(mode) < 0) adminFail_('info.i1.apply.mode');
  var A = {
    mode: mode, url: infoUrl_(ap.url, L.apply_url, 'info.i1.apply.url', mode !== 'none'),
    e: '', window: { from: adminIso_(aw.from, 'info.i1.apply.window.from', false), to: adminIso_(aw.to, 'info.i1.apply.window.to', false) },
    status: str_(ap.status || ''), capacity: infoCount_(ap.capacity, 'info.i1.apply.capacity'),
    on_full: ap.on_full === 'waitlist' ? 'waitlist' : 'close', text: adminText_(ap.text, L.apply_text, 'info.i1.apply.text')
  };
  if (mode === 'none') A.url = '';
  if (mode === 'webapp') {
    A.e = str_(ap.e);
    if (!E_RE.test(A.e)) adminFail_('info.i1.apply.e');
  }
  if (A.status && STATUSES.indexOf(A.status) < 0) adminFail_('info.i1.apply.status');
  return {
    v: 1, kind_label: adminText_(x.kind_label, L.kind_label, 'info.i1.kind_label'), starts_at: starts, ends_at: ends,
    co_hosts: infoArr_(x.co_hosts, INFO_MAX.co_hosts, 'info.i1.co_hosts').map(function (c) { return adminText_(c, L.co_host, 'info.i1.co_hosts', true); }),
    headline: adminText_(x.headline, L.headline, 'info.i1.headline'), fee: adminText_(x.fee, L.fee, 'info.i1.fee'),
    audience: { text: adminText_(aud.text, L.audience, 'info.i1.audience.text'), capacity: infoCount_(aud.capacity, 'info.i1.audience.capacity') },
    notices: infoArr_(x.notices, INFO_MAX.notices, 'info.i1.notices').map(function (n) {
      n = obj_(n);
      var dt = str_(n.date);
      if (!DATE_RE.test(dt) || isNaN(Date.parse(dt + 'T00:00:00Z'))) adminFail_('info.i1.notices.date');
      return { date: dt, text: adminText_(n.text, L.notice, 'info.i1.notices.text', true) };
    }),
    directions: {
      address: adminText_(d.address, L.address, 'info.i1.directions.address'),
      map_url: infoUrl_(d.map_url, L.url, 'info.i1.directions.map_url'),
      parking: adminText_(d.parking, L.parking, 'info.i1.directions.parking'),
      transit: adminText_(d.transit, L.transit, 'info.i1.directions.transit'),
      arrive_by: adminText_(d.arrive_by, L.arrive_by, 'info.i1.directions.arrive_by'),
      bring: adminText_(d.bring, L.bring, 'info.i1.directions.bring'),
      links: infoArr_(d.links, INFO_MAX.links, 'info.i1.directions.links').map(function (k) {
        k = obj_(k);
        return { name: adminText_(k.name, L.link_name, 'info.i1.directions.links.name', true), url: infoUrl_(k.url, L.url, 'info.i1.directions.links.url', true) };
      }),
      etc: adminText_(d.etc, L.etc, 'info.i1.directions.etc')
    },
    event_status: es, status_note: adminText_(x.status_note, L.status_note, 'info.i1.status_note'),
    apply: A
  };
}

function infoI2_(x) {
  if (!x || typeof x !== 'object' || Array.isArray(x)) adminFail_('info.i2');
  if (x.v !== 1) adminFail_('info.i2.v');
  var L = INFO_LIMITS, total = 0;
  var intro = infoArr_(x.intro, INFO_MAX.intro, 'info.i2.intro').map(function (p) {
    var t = infoMultiline_(p, L.intro, 'info.i2.intro');
    total += t.length;
    return t;
  }).filter(function (t) { return t; });
  if (total > L.intro) adminFail_('info.i2.intro');
  return {
    v: 1, intro: intro,
    program: infoArr_(x.program, INFO_MAX.program, 'info.i2.program').map(function (r) {
      r = obj_(r);
      return {
        start: infoHhmm_(r.start, 'info.i2.program.start', false), end: infoHhmm_(r.end, 'info.i2.program.end', false),
        title: adminText_(r.title, L.prog_title, 'info.i2.program.title', true),
        section: adminText_(r.section, L.prog_section, 'info.i2.program.section'),
        affiliation: adminText_(r.affiliation, L.affiliation, 'info.i2.program.affiliation'),
        topic: adminText_(r.topic, L.topic, 'info.i2.program.topic'), owner: adminText_(r.owner, L.owner, 'info.i2.program.owner')
      };
    }),
    talks: infoArr_(x.talks, INFO_MAX.talks, 'info.i2.talks').map(function (r) {
      r = obj_(r);
      return {
        topic: adminText_(r.topic, L.topic, 'info.i2.talks.topic'), affiliation: adminText_(r.affiliation, L.affiliation, 'info.i2.talks.affiliation'),
        owner: adminText_(r.owner, L.owner, 'info.i2.talks.owner')
      };
    })
  };
}

// 접수 기간 글: '2026. 12. 1.(화) 09:00 ~ 2026. 12. 3.(목) 18:00'(서울 시각). 로컬이 window_text를 보내면 그것을 쓴다
function dateText_(iso, withTime) {
  if (!iso || isNaN(Date.parse(iso))) return '';
  var p = Utilities.formatDate(new Date(Date.parse(iso)), 'Asia/Seoul', 'yyyy|M|d|u|HH:mm').split('|');
  return p[0] + '. ' + p[1] + '. ' + p[2] + '.(' + '월화수목금토일'.charAt(Number(p[3]) - 1) + ')' + (withTime ? ' ' + p[4] : '');
}
function windowText_(from, to) {
  var a = dateText_(from, true), z = dateText_(to, true);
  if (!a && !z) return '';
  return (a ? a + ' ' : '') + '~ ' + z;
}

function applyQuestions_(qs) {
  if (qs === undefined || qs === null) return [];
  if (!Array.isArray(qs) || qs.length > 5) adminFail_('questions');
  var seen = {};
  return qs.map(function (q) {
    q = obj_(q);
    var id = str_(q.id);
    if (!QID_APPLY_RE.test(id) || seen[id]) adminFail_('questions.id');
    seen[id] = true;
    var kind = str_(q.kind);
    if (['choice', 'multi', 'short'].indexOf(kind) < 0) adminFail_('questions.kind');
    var opts = kind === 'short' ? [] : adminList_(q.options, 10, 60, 'questions.options');
    if (kind !== 'short' && !opts.length) adminFail_('questions.options');
    return { id: id, label: adminText_(q.label, 60, 'questions.label', true), kind: kind, options: opts, required: q.required === true };
  });
}

function surveyQuestions_(qs) {
  if (!Array.isArray(qs) || !qs.length || qs.length > 60) adminFail_('questions');
  var seen = {};
  return qs.map(function (q) {
    q = obj_(q);
    var id = str_(q.id);
    if (!QID_SURVEY_RE.test(id) || seen[id]) adminFail_('questions.id');
    seen[id] = true;
    var kind = str_(q.kind);
    if (['scale5', 'choice', 'text'].indexOf(kind) < 0) adminFail_('questions.kind');
    var out = { id: id, kind: kind, label: adminText_(q.label, 120, 'questions.label', true) };
    var grp = adminText_(q.group, 40, 'questions.group');
    if (grp) out.group = grp;
    if (kind === 'choice') {
      out.options = adminList_(q.options, 10, 40, 'questions.options');
      if (!out.options.length) adminFail_('questions.options');
    }
    if (kind === 'scale5' && q.low_reason === true) out.low_reason = true;
    return out;
  });
}

function opClose_(b) {
  var e = str_(b.e), kind = str_(b.kind);
  if (!E_RE.test(e) || PAGE_KINDS.indexOf(kind) < 0) return { ok: false, code: 'bad_request' };
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(LOCK_MS)) return { ok: false, code: 'busy' };
  try {
    var ev = getJson_('ev:' + e);
    if (!ev || !ev.pages || !ev.pages[kind]) return { ok: false, code: 'not_found' };
    ev.pages[kind].status = 'closed';
    props_().setProperty('ev:' + e, JSON.stringify(ev));
    if (kind === 'info') props_().deleteProperty('i2:' + e);         // 안내만 화면은 i2를 쓰지 않는다(6-3)
    return { ok: true, e: e, kind: kind, status: 'closed' };
  } finally { lock.releaseLock(); }
}

// op=count {e, ack_log?} → {ok, e, exists, counts:{종류: 남은 행}, valid, waitlist, busy:{종류: n}, pages:{종류: 자세히},
//   log:[{kind, deleted, at, trigger}], log_at, log_acked}. ack_log가 log_at과 같을 때만 기록을 지운다(받아 간 뒤)
function opCount_(b) {
  var e = str_(b.e);
  if (!E_RE.test(e)) return { ok: false, code: 'bad_request' };
  var ev = getJson_('ev:' + e);
  var cache = CacheService.getScriptCache();
  var pages = {}, counts = {}, busy = {};
  Object.keys(TAB).forEach(function (kind) {
    var sh = sheet_(e, kind, false);
    var rows = sh ? Math.max(0, sh.getLastRow() - 1) : 0;
    var testRows = 0;
    if (sh && rows > 0) {
      var tv = sh.getRange(2, COLS[kind].indexOf('test') + 1, rows, 1).getValues();
      tv.forEach(function (r) { if (String(r[0]).replace(/^'/, '') === '1') testRows++; });
    }
    counts[kind] = rows;
    busy[kind] = Number(cache.get('bz:' + e + ':' + kind) || 0);
    pages[kind] = {
      exists: !!(ev && ev.pages && ev.pages[kind]), status: ev && ev.pages && ev.pages[kind] ? ev.pages[kind].status : null,
      rows: rows, test_rows: testRows, last_seq: getNum_('seq:' + e + ':' + kind), cnt: getNum_('cnt:' + e + ':' + kind)
    };
  });
  if (ev && ev.pages && ev.pages.info) {                              // 소개는 응답이 없다(부록 A-1): 남은 행 0
    counts.info = 0;
    busy.info = 0;
    pages.info = { exists: true, status: ev.pages.info.status, rows: 0, test_rows: 0, last_seq: 0, cnt: 0, i1: props_().getProperty('i1:' + e) !== null, i2: props_().getProperty('i2:' + e) !== null };
  }
  var log = getJson_('log:' + e);
  var acked = false;
  if (log && b.ack_log && str_(b.ack_log) === log.at) { props_().deleteProperty('log:' + e); acked = true; }
  return {
    ok: true, e: e, exists: !!ev, counts: counts, valid: getNum_('valid:' + e + ':apply'), waitlist: getNum_('wl:' + e + ':apply'),
    busy: busy, pages: pages, log: log ? log.items : [], log_at: log ? log.at : null, log_acked: acked
  };
}

// op=export {e, kind, after_seq, limit, with_sig} → {ok, schema_version, columns, rows, next_seq}
//   rows는 seq 오름차순, 칸은 모두 문자열. 끝은 rows.length < limit 또는 next_seq가 그대로인 것으로 안다.
//   만족도는 시트 answers JSON을 지금 문항 순서의 열(s1.., t1.., why_s1..)로 펼친다(schemas.py)
function opExport_(b) {
  var e = str_(b.e), kind = str_(b.kind);
  if (!E_RE.test(e) || !TAB[kind]) return { ok: false, code: 'bad_request' };
  var after = Number(b.after_seq || 0);
  if (!(after >= 0) || Math.floor(after) !== after) return { ok: false, code: 'bad_request', field: 'after_seq' };
  var limit = b.limit === undefined || b.limit === null ? EXPORT_DEFAULT : Number(b.limit);
  if (!(limit >= 1) || Math.floor(limit) !== limit) return { ok: false, code: 'bad_request', field: 'limit' };
  limit = Math.min(EXPORT_MAX, limit);
  var withSig = b.with_sig !== false;
  var cols = COLS[kind];
  var outCols = cols.filter(function (c) { return withSig || c !== 'sig_png'; });
  var mid = null;
  if (kind === 'survey') {
    mid = [];
    ((getJson_('q:' + e + ':survey') || {}).questions || []).forEach(function (q) {
      mid.push(q.id);
      if (q.low_reason) mid.push('why_' + q.id);
    });
    var ai = outCols.indexOf('answers');
    outCols = outCols.slice(0, ai).concat(mid, outCols.slice(ai + 1));
  }
  var sh = sheet_(e, kind, false);
  var n = sh ? sh.getLastRow() - 1 : 0;
  var base = { ok: true, schema_version: SCHEMA_VERSION, columns: outCols, rows: [], next_seq: after };
  if (n <= 0) return base;
  var seqCol = cols.indexOf('seq') + 1;
  var seqs = sh.getRange(2, seqCol, n, 1).getValues().map(function (r) { return Number(String(r[0]).replace(/^'/, '')) || 0; });
  var idx = [];
  for (var i = 0; i < n; i++) if (seqs[i] > after) idx.push(i);
  idx.sort(function (x, y) { return seqs[x] - seqs[y]; });
  var take = idx.slice(0, limit);
  if (!take.length) return base;
  var lo = Math.min.apply(null, take), hi = Math.max.apply(null, take);
  var block = sh.getRange(2 + lo, 1, hi - lo + 1, cols.length).getValues();
  var cell = function (x) { return x instanceof Date ? x.toISOString() : (x === null || x === undefined ? '' : String(x)); };
  base.rows = take.map(function (i2) {
    var r = block[i2 - lo];
    var out = [];
    cols.forEach(function (c, ci) {
      if (!withSig && c === 'sig_png') return;
      if (c === 'answers' && mid) {
        var a = parse_(cell(r[ci]).replace(/^'/, '')) || {};
        mid.forEach(function (k) { out.push(a[k] === undefined || a[k] === null ? '' : String(a[k])); });
        return;
      }
      out.push(cell(r[ci]));
    });
    return out;
  });
  base.next_seq = seqs[take[take.length - 1]];
  return base;
}

function opPurge_(b) {
  var e = str_(b.e);
  if (!E_RE.test(e)) return { ok: false, code: 'bad_request' };
  var kind = b.kind === undefined || b.kind === null ? '' : str_(b.kind);
  // info는 응답이 없어 접수 번호로 지울 것이 없다 — 행사째 지우기(all)만 받는다
  if (kind && !TAB[kind] && !(kind === 'info' && b.all === true)) return { ok: false, code: 'bad_request', field: 'kind' };
  if (b.all === true) {
    if (b.confirm !== 'DELETE ' + e) return { ok: false, code: 'confirm' };
    var lockA = LockService.getScriptLock();
    if (!lockA.tryLock(LOCK_MS)) return { ok: false, code: 'busy' };
    try {
      var deleted = {};
      var evA = getJson_('ev:' + e);
      var kinds = kind ? [kind] : Object.keys(TAB).concat(evA && evA.pages && evA.pages.info ? ['info'] : []);
      kinds.forEach(function (k) { deleted[k] = dropKind_(e, k); });
      return { ok: true, e: e, deleted: deleted, remaining: 0 };
    } finally { lockA.releaseLock(); }
  }
  if (!kind) return { ok: false, code: 'bad_request', field: 'kind' };
  var rids = b.rids;
  if (!Array.isArray(rids) || !rids.length || rids.length > PURGE_RIDS_MAX) return { ok: false, code: 'bad_request', field: 'rids' };
  var want = {};
  for (var i = 0; i < rids.length; i++) {
    if (typeof rids[i] !== 'string' || !RID_RE.test(rids[i])) return { ok: false, code: 'bad_request', field: 'rids' };
    want[rids[i]] = true;
  }
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(LOCK_MS)) return { ok: false, code: 'busy' };
  try {
    var sh = sheet_(e, kind, false);
    var n = sh ? sh.getLastRow() - 1 : 0;
    if (n <= 0) return { ok: true, e: e, kind: kind, deleted: 0, remaining: 0 };
    var ids = sh.getRange(2, 1, n, 1).getValues();
    var del = 0;
    for (var r = n - 1; r >= 0; r--) {                                // 아래부터 지워 행 번호가 밀리지 않게
      if (want[String(ids[r][0]).replace(/^'/, '')]) { sh.deleteRow(r + 2); del++; }
    }
    SpreadsheetApp.flush();
    return { ok: true, e: e, kind: kind, deleted: del, remaining: Math.max(0, sh.getLastRow() - 1) };
  } finally { lock.releaseLock(); }
}

function opRotate_(b, now) {
  var e = str_(b.e);
  if (!E_RE.test(e)) return { ok: false, code: 'bad_request' };
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(LOCK_MS)) return { ok: false, code: 'busy' };
  try {
    var ev = getJson_('ev:' + e);
    if (!ev) return { ok: false, code: 'not_found' };
    if (b.link_v !== undefined) {                                      // 개인 링크 판 올리기(옛 판 링크 무효)
      var sp = ev.pages.sign;
      var nv = Number(b.link_v);
      if (!sp || !(nv > Number(sp.link_v)) || Math.floor(nv) !== nv || nv > 9999) return { ok: false, code: 'bad_request', field: 'link_v' };
      sp.link_v = nv;
      props_().setProperty('ev:' + e, JSON.stringify(ev));
      return { ok: true, e: e, link_v: nv };
    }
    var a = str_(b.access);
    if (!ACCESS[a]) return { ok: false, code: 'bad_request', field: 'access' };
    var page = ev.pages[ACCESS[a]];
    var slot = page && page.tokens && page.tokens[a];
    if (!slot) return { ok: false, code: 'not_found' };
    // {hash, grace_hours} 또는 로컬 클라이언트 모양 {token_sha, prev_sha, prev_until}
    var h = str_(b.token_sha !== undefined ? b.token_sha : b.hash);
    if (!HASH_RE.test(h) || h === slot.h) return { ok: false, code: 'bad_request', field: 'hash' };
    var prev = (slot.prev || []).filter(function (pv) { return Date.parse(pv.until) > now.getTime(); });
    if (b.prev_sha !== undefined || b.prev_until !== undefined) {
      var psha = b.prev_sha === null || b.prev_sha === undefined ? '' : str_(b.prev_sha);
      if (psha) {
        if (psha !== slot.h) return { ok: false, code: 'bad_request', field: 'prev_sha' };   // 지금 토큰만 유예로 돌릴 수 있다
        var pu = Date.parse(str_(b.prev_until));
        if (isNaN(pu) || pu > now.getTime() + PREV_GRACE_MAX_H * 3600000) return { ok: false, code: 'bad_request', field: 'prev_until' };
        if (pu > now.getTime()) prev.push({ h: slot.h, until: new Date(pu).toISOString() });
      }
    } else {
      var grace = b.grace_hours === undefined ? PREV_GRACE_H : Number(b.grace_hours);
      if (!(grace >= 0 && grace <= PREV_GRACE_MAX_H)) return { ok: false, code: 'bad_request', field: 'grace_hours' };
      if (grace > 0) prev.push({ h: slot.h, until: new Date(now.getTime() + grace * 3600000).toISOString() });
    }
    page.tokens[a] = { h: h, prev: prev };
    var s = JSON.stringify(ev);
    if (bytes_(s) > PROP_MAX_BYTES) return { ok: false, code: 'too_large', prop: 'ev', bytes: bytes_(s), max: PROP_MAX_BYTES };
    props_().setProperty('ev:' + e, s);
    return { ok: true, e: e, access: a, prev: prev.length };
  } finally { lock.releaseLock(); }
}

function adminFail_(field) { var er = new Error('bad_request'); er.adminCode = 'bad_request'; er.adminField = field; throw er; }
function adminText_(x, max, field, required) {
  if (x === undefined || x === null) x = '';
  if (typeof x !== 'string') adminFail_(field);
  var s = x.normalize('NFC').replace(/[\u0000-\u001F\u007F‪-‮⁦-⁩]/g, '').trim();
  if ((required && !s) || s.length > max) adminFail_(field);
  return s;
}
function adminIso_(x, field, required) {
  if (x === undefined || x === null || x === '') { if (required) adminFail_(field); return null; }
  if (typeof x !== 'string' || x.length > 40 || isNaN(Date.parse(x))) adminFail_(field);
  return new Date(Date.parse(x)).toISOString();
}
function adminInt_(x, lo, hi, field, dflt) {
  if (x === undefined || x === null) return dflt;
  if (typeof x !== 'number' || Math.floor(x) !== x || x < lo || x > hi) adminFail_(field);
  return x;
}
function adminList_(x, maxN, maxLen, field) {
  if (x === undefined || x === null) return [];
  if (!Array.isArray(x) || x.length > maxN) adminFail_(field);
  var out = [];
  x.forEach(function (s) { s = adminText_(s, maxLen, field, true); if (out.indexOf(s) >= 0) adminFail_(field); out.push(s); });
  return out;
}

// =============================================================================== 삭제 기한(질문 9, 2-9)
function expireOne_(now) {
  var all = props_().getProperties();
  var keys = Object.keys(all).filter(function (k) { return k.indexOf('ev:') === 0; });
  for (var i = 0; i < keys.length; i++) {
    var ev = parse_(all[keys[i]]);
    if (!ev || !ev.pages) continue;
    var due = Object.keys(ev.pages).some(function (k) { var pb = ev.pages[k].purge_by; return pb && Date.parse(pb) <= now.getTime(); });
    var ek = keys[i].slice(3);
    if (!due && !(infoEnded_(ev.pages.info, now) && Object.prototype.hasOwnProperty.call(all, 'i2:' + ek))) continue;
    var lock = LockService.getScriptLock();
    if (!lock.tryLock(5000)) return 0;
    try { return expireEvent_(keys[i].slice(3), now, 1, 'lazy'); } finally { lock.releaseLock(); }   // 한 번에 한 행사만
  }
  return 0;
}

// 잠금 안에서 부른다. 기한 지난 종류의 탭·속성을 지우고 값 없는 기록(log:<e>)을 남긴다
function expireEvent_(e, now, maxKinds, how) {
  var ev = getJson_('ev:' + e);
  if (!ev || !ev.pages) return 0;
  var done = 0;
  var log = getJson_('log:' + e) || { items: [] };
  Object.keys(ev.pages).forEach(function (kind) {
    if (done >= maxKinds) return;
    var pb = ev.pages[kind].purge_by;
    if (!pb || Date.parse(pb) > now.getTime()) return;
    var rows = dropKind_(e, kind);
    log.items.push({ kind: kind, deleted: rows, at: now.toISOString(), trigger: how });
    done++;
  });
  var evNow = getJson_('ev:' + e);
  if (evNow && evNow.pages && infoEnded_(evNow.pages.info, now)) dropInfoBody_(e);   // 안내만이 된 소개의 i2(6-3)
  if (done) {
    log.at = now.toISOString();
    if (log.items.length > 20) log.items = log.items.slice(-20);
    props_().setProperty('log:' + e, JSON.stringify(log));
  }
  return done;
}

// 소개 페이지가 안내만 화면인가(closed 또는 visible_until 지남, 6-2 순서 3)
function infoEnded_(page, now) {
  return !!page && (page.status === 'closed' || !!(page.visible_until && now.getTime() >= Date.parse(page.visible_until)));
}
// 안내만이 된 소개의 i2(소개글·일정·발표, 가장 큰 몫)를 지운다. 이미 없으면 아무것도 하지 않는다
function dropInfoBody_(e) {
  if (props_().getProperty('i2:' + e) === null) return false;
  props_().deleteProperty('i2:' + e);
  return true;
}

// 한 종류의 탭과 그 종류 속성(q·cnt·seq·valid·wl·rt·pp)을 지운다. 그 행사에 남은 종류가 없으면 행사 설정과
// 행사 단위 속성도 지운다(log:<e>는 남김 — 로컬이 받아 가면 지움). 지운 행 수를 돌려준다.
// 다시 올리면 config의 page.last_seq로 커서를 되살린다(seq가 뒤로 가지 않게)
function dropKind_(e, kind) {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var sh = TAB[kind] ? sheet_(e, kind, false) : null;               // info는 시트 탭이 없다
  var rows = sh ? Math.max(0, sh.getLastRow() - 1) : 0;
  if (sh) ss.deleteSheet(sh);
  if (kind === 'info') { props_().deleteProperty('i1:' + e); props_().deleteProperty('i2:' + e); }
  var pre = ':' + e + ':' + kind;
  var all = props_().getProperties();
  Object.keys(all).forEach(function (k) {
    var c = k.indexOf(':');
    if (c < 0) return;
    var rest = k.slice(c);
    if (rest === pre || rest.indexOf(pre + ':') === 0) props_().deleteProperty(k);
  });
  var ev = getJson_('ev:' + e);
  if (ev && ev.pages && ev.pages[kind]) {
    delete ev.pages[kind];
    if (Object.keys(ev.pages).length) props_().setProperty('ev:' + e, JSON.stringify(ev));
    else props_().deleteProperty('ev:' + e);
  }
  if (!getJson_('ev:' + e)) {
    var rest2 = props_().getProperties();
    Object.keys(rest2).forEach(function (k) {
      if (k.indexOf('log:') === 0) return;
      var c2 = k.indexOf(':');
      if (c2 >= 0 && (k.slice(c2) === ':' + e || k.slice(c2).indexOf(':' + e + ':') === 0)) props_().deleteProperty(k);
    });
  }
  return rows;
}

// =============================================================================== 화면 맥락
function publicCtx_(v, now) {
  var ev = v.ev, page = v.page;
  if (v.kind === 'info') return infoCtx_(v, now);
  var ctx = {
    kind: v.kind, p: v.p, access: v.access, test: v.test, personal: v.personal,
    kiosk: v.p === 'k', kiosk_idle_sec: v.p === 'k' ? (page.kiosk_idle_sec || 120) : 0,
    facts: ev.facts, label: KIND_LABEL[v.kind], window: (page.texts && page.texts.window) || '',
    purge_by: (page.texts && page.texts.purge_by) || '', google_contact: ev.google_contact || '',
    limits: LIMITS, sig: SIG, abroad_items: abroadItems_(v.kind, page), consent_version: page.consent_version || ''
  };
  var r = nextRender_(v, now);
  ctx.rt = r.rt; ctx.rs = r.rs;
  if (v.kind === 'apply') {
    ctx.apply = {
      mode: page.mode, intro: page.intro || '', ask: page.ask, parking: !!page.parking, sub_events: page.sub_events || [],
      questions: (getJson_('q:' + v.e + ':apply') || {}).questions || [], consent: page.consent || {},
      full: !v.test && applyState_(ev, page, now) === 'full'           // 소개 화면 신청 버튼과 같은 판정(6-5)
    };
  } else if (v.kind === 'survey') {
    ctx.survey = {
      groups: page.groups || [], labels: LABEL_SETS[page.label_set] || LABEL_SETS.agree,
      questions: (getJson_('q:' + v.e + ':survey') || {}).questions || []
    };
  }
  return ctx;
}

// 국외 보관 고지 ⓐ 항목: 이 페이지에서 실제로 저장하는 열 그대로(2-8)
function abroadItems_(kind, page) {
  var A = ABROAD_ITEM, out = [];
  if (kind === 'apply') {
    var ask = page.ask || {};
    out.push(A.name, A.affiliation);
    if (ask.position !== false) out.push(A.position);
    if (ask.phone !== false) out.push(A.phone);
    if (ask.email !== false) out.push(A.email);
    if (page.parking && ask.car !== false) out.push(A.car_plate);
    out.push(A.attendance);
    if ((page.sub_events || []).length) out.push(A.sub_events);
    out.push(A.q, A.consent, A.at);
  } else if (kind === 'sign') {
    out.push(A.name, A.affiliation, A.position, A.sig_png, A.at, A.consent);
  } else {
    out.push(A.score, A.text, A.group, A.at);
  }
  return out;
}

function errorPage_(v) {
  var msg = {
    invalid: '링크가 올바르지 않습니다. 받은 링크나 QR을 다시 확인하세요.',
    expired: '링크 사용 기간이 지났습니다. 주최 측에 문의하세요.',
    not_open: '접수 기간이 아닙니다.',
    closed: '접수가 마감되었습니다.',
    under14: '이 행사는 웹으로 신청·서명을 받지 않습니다. 법정대리인 동의서(종이)로 참가하세요.'
  }[v.code] || '링크가 올바르지 않습니다. 받은 링크나 QR을 다시 확인하세요.';
  var h = '<!doctype html><meta charset="utf-8"><body style="font:16px/1.6 -apple-system,\'Apple SD Gothic Neo\',\'Malgun Gothic\',\'Noto Sans KR\',sans-serif;padding:24px;color:#1a1a1a">';
  if (v.title) h += '<h1 style="font-size:20px;margin:0 0 8px">' + esc_(v.title) + '</h1>';
  h += '<p>' + esc_(msg) + '</p>';
  if (v.window) h += '<p style="color:#5b6470">접수 기간: ' + esc_(v.window) + '</p>';
  if (v.contact) h += '<p style="color:#5b6470">문의: ' + esc_(v.contact) + '</p>';
  h += '</body>';
  return HtmlService.createHtmlOutput(h).setTitle('안내').addMetaTag('viewport', 'width=device-width, initial-scale=1');
}

// =============================================================================== 시트(R5·R11)
function sheet_(e, kind, create) {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var name = TAB[kind] + e;                                          // 서버가 짓는 이름(R11)
  var sh = ss.getSheetByName(name);
  if (!sh && create) {
    sh = ss.insertSheet(name);
    var cols = COLS[kind];
    sh.getRange(1, 1, sh.getMaxRows(), cols.length).setNumberFormat('@');   // 일반 텍스트: 날짜·숫자 자동 변환 막기
    sh.getRange(1, 1, 1, cols.length).setValues([cols]);
    sh.setFrozenRows(1);
  }
  return sh;
}
function ensureRows_(sh, row) {
  var max = sh.getMaxRows();
  if (row <= max) return;
  sh.insertRowsAfter(max, Math.max(500, row - max));
  sh.getRange(max + 1, 1, sh.getMaxRows() - max, sh.getMaxColumns()).setNumberFormat('@');
}

// 수식 무력화(R5, app/textsafe.neutralize_formula와 같은 규칙): 탭·CR·LF로 시작하거나 앞 공백을 걷은 첫 글자가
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

// =============================================================================== 작은 도우미
function now_() { return new Date(); }
function props_() { return PropertiesService.getScriptProperties(); }
function parse_(s) { if (!s) return null; try { return JSON.parse(s); } catch (err) { return null; } }
function getJson_(k) { return parse_(props_().getProperty(k)); }
function putJson_(k, o) {
  var s = JSON.stringify(o);
  if (bytes_(s) > PROP_MAX_BYTES) throw new Error('too_large');
  props_().setProperty(k, s);
}
// 스크립트 속성 전체 크기(키 + 값, UTF-8 바이트). 할당량 500KB를 넘기기 전에 쓰기를 멈추는 데 쓴다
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
function quotaMark_() { try { CacheService.getScriptCache().put('pq', '1', 21600); } catch (err) { /* 무시 */ } }
function getNum_(k) { return Number(props_().getProperty(k) || 0) || 0; }
function setNum_(k, n) { props_().setProperty(k, String(n)); }
function str_(x) { return typeof x === 'string' ? x : (typeof x === 'number' ? String(x) : ''); }
function obj_(x) { return x && typeof x === 'object' && !Array.isArray(x) ? x : {}; }
function utf8_(s) { return Utilities.newBlob(String(s)).getBytes(); }
function bytes_(s) { return utf8_(s).length; }                       // 속성 크기는 UTF-8 바이트(4-2)
function adminKey_() {
  var k = String(props_().getProperty('ADMIN_KEY') || '').trim();
  return k.length >= 32 ? k : null;
}
function hmac_(key, msg) { return Utilities.computeHmacSha256Signature(utf8_(msg), typeof key === 'string' ? utf8_(key) : key); }
function derive_(purpose, e, v) {
  var k = adminKey_();
  if (!k) return null;
  return hmac_(k, purpose + '|' + e + (v === undefined || v === null ? '' : '|' + v));
}
function dedupe_(e, key) { return b64u_(hmac_(derive_('dedupe', e), key)).slice(0, 16); }
function b64u_(b) { return Utilities.base64EncodeWebSafe(b).replace(/=+$/, ''); }
function sha256hex_(s) {
  var b = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, utf8_(s));
  return b.map(function (x) { var h = ((x & 255) + 256).toString(16); return h.slice(-2); }).join('');
}
// 접수 번호 22자. 첫 글자가 '-'면 시트에서 수식 무력화 '가 붙으므로 다시 만든다
function newRid_() {
  for (var i = 0; i < 8; i++) {
    var seed = Utilities.getUuid() + '|' + Date.now() + '|' + Math.random() + '|' + i;
    var r = b64u_(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, utf8_(seed))).slice(0, 22);
    if (r.charAt(0) !== '-') return r;
  }
  return 'A' + r.slice(1);
}
// 상수 시간 비교(R2). 길이가 달라도 b의 길이만큼 돈다
function safeEq_(a, b) {
  a = String(a); b = String(b);
  if (!a.length || !b.length) return false;
  var d = a.length ^ b.length;
  for (var i = 0; i < b.length; i++) d |= a.charCodeAt(i % a.length) ^ b.charCodeAt(i);
  return d === 0;
}
function esc_(s) { return String(s || '').replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
function json_(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }

// 참석자 응답(R10): 사람이 아닌 기기·행사 상태만 다른 코드. 새 접수·고침·재서명·취소는 모두 code 'ok'
function res_(code) {
  var m = {
    invalid: '링크가 올바르지 않습니다. 페이지를 새로 고친 뒤 다시 시도하세요.',
    expired: '링크 사용 기간이 지났습니다.',
    not_open: '접수 기간이 아닙니다.',
    closed: '접수가 마감되었습니다.',
    under14: '이 행사는 웹으로 받지 않습니다.',
    full: '접수 인원이 다 찼습니다. 문의처로 연락하세요.',
    busy: '지금 접속이 많습니다. 잠시 뒤 다시 누르세요.',
    too_fast: '잠시 뒤 다시 눌러 주세요.',
    stale: '화면을 연 지 오래되었습니다. 페이지를 새로 고친 뒤 다시 내 주세요.',
    unavailable: '지금은 접수를 받을 수 없습니다. 문의처로 연락하세요.'
  };
  return { ok: false, code: code, message: m[code] || m.invalid };
}
function inputRes_(field, why) {
  var label = FIELD_LABEL[field] || '입력';
  var m = why === 'required' ? label + '을(를) 확인해 주세요.' :
          why === 'length' ? label + '이(가) 너무 깁니다.' :
          why === 'consent' ? '필수 동의·확인에 체크해야 제출할 수 있습니다.' :
          why === 'size' ? '서명이 너무 작거나 큽니다. 다시 그려 주세요.' :
          label + ' 형식을 확인해 주세요.';
  return { ok: false, code: 'input', field: field, message: m };
}
