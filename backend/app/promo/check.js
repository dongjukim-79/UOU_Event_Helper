/* 4단계 홍보물 측정 스크립트 — docs/stage4-design.md 4-2 `window.__check(opt)`.
 *
 * render-probe의 CHECK_JS(_local/research/stage4/render-probe-files/common.py)를 옮기고 보완 3가지
 * (D12 pointer-events 주입, D18 조상 opacity 곱, D11 의사 요소 경고)와 숨은 슬롯(D17)·금지 구역·빈 공간·
 * 로고·QR·filter 검사를 더했다. 결과에는 **문구를 넣지 않는다**: 요소 위치(data-role·data-slot·data-fact·순번)와
 * 수치만 담는다(6장 '위치는 판형과 data-role로, 문구는 넣지 않는다').
 *
 * 페이지 CSP가 script-src 'none'이어도 page.evaluate(CDP)로 이 파일을 넣으면 돈다(실측: test_promo_render).
 *
 * opt = {
 *   safePx, minFontPx, floorPx,            // 안전 여백, 글자 하한, --fs-floor(px)
 *   keepout: [[x,y,w,h] px],               // 금지 구역(X배너 아일렛)
 *   minLogoPx, qrMinPx, minModulePx,       // 로고 최소 높이, QR 최소 한 변(여백 제외), QR 모듈 하한
 *   qrBorder,                              // QR SVG의 흰 여백 모듈 수(segno border)
 *   slots: ['logo','qr'],                  // 반드시 그려져야 하는 슬롯
 *   optionalSlots: ['qr'],                 // 틀이 '생략 가능'으로 선언한 슬롯(질문 16) — 숨어도 오류 아님
 *   emptyFill, emptyBand,                  // 빈 공간 휴리스틱(내용 면적 비, 가장 큰 빈 띠 비)
 *   overflowOnly                           // 맞춤 고리 안: 넘침·겹침 계열만 잰다(빠르게)
 * }
 * → {W, H, issues:[{check, where, value, limit}], texts:[{i, where, rect:[l,t,r,b], color:[r,g,b,a], fontPx, large,
 *     css}], floorHits, textCount}
 */
window.__check = function (opt) {
  opt = opt || {};
  const doc = document.documentElement;
  const W = doc.clientWidth, H = doc.clientHeight;
  const safe = opt.safePx || 0, minFont = opt.minFontPx || 0, floorPx = opt.floorPx || 0, tol = 0.5;
  const only = !!opt.overflowOnly;
  const issues = [];
  const seenIssue = new Set();
  const SKIP_ROLES = new Set(['background', 'deco', 'decoration', 'poster', 'bleed']);

  // ---- 위치 이름(문구 없이) --------------------------------------------------------------
  const roleCount = {};
  document.querySelectorAll('[data-role]').forEach(e => { const r = e.dataset.role; roleCount[r] = (roleCount[r] || 0) + 1; });
  const roleIndex = new Map();
  { const c = {}; document.querySelectorAll('[data-role]').forEach(e => { const r = e.dataset.role; c[r] = (c[r] || 0); roleIndex.set(e, c[r]); c[r]++; }); }
  const whereOf = el => {
    if (!el || !el.closest) return 'body';
    const f = el.closest('[data-fact]'); if (f) return 'fact:' + f.dataset.fact;
    const s = el.closest('[data-slot]'); if (s) return 'slot:' + s.dataset.slot;
    const r = el.closest('[data-role]');
    if (!r) return 'body';
    const name = r.dataset.role;
    return roleCount[name] > 1 ? name + '#' + roleIndex.get(r) : name;
  };
  const add = (check, el, value, limit, whereOverride) => {
    const where = whereOverride || whereOf(el);
    const key = check + '|' + where;
    if (seenIssue.has(key)) return;
    seenIssue.add(key);
    issues.push({check, where, value: value === undefined || value === null ? null : +(+value).toFixed(2),
                 limit: limit === undefined || limit === null ? null : +(+limit).toFixed(2)});
  };

  // ---- 검사 동안만 모든 요소를 hit-test 대상으로(D12: pointer-events:none 덮개) ---------
  const pe = document.createElement('style');
  pe.setAttribute('data-ueh-check', '');
  pe.textContent = '*{pointer-events:auto !important}';
  document.head.appendChild(pe);

  try {
    // ---- 글자 담은 요소(직접 텍스트 노드가 있는 요소) -------------------------------------
    const textEls = [];
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const seen = new Set();
    while (walker.nextNode()) {
      const n = walker.currentNode; if (!n.nodeValue.trim()) continue;
      const el = n.parentElement; if (!el || seen.has(el)) continue;
      if (el.closest('svg') || el.closest('style') || el.closest('script')) continue;
      seen.add(el); textEls.push(el);
    }
    const textRects = el => {
      const rs = [];
      for (const n of el.childNodes) if (n.nodeType === 3 && n.nodeValue.trim()) {
        const r = document.createRange(); r.selectNodeContents(n);
        for (const q of r.getClientRects()) if (q.width > 0 && q.height > 0) rs.push(q);
      }
      return rs;
    };
    const union = rs => rs.reduce((a, r) => a ? {left: Math.min(a.left, r.left), top: Math.min(a.top, r.top),
      right: Math.max(a.right, r.right), bottom: Math.max(a.bottom, r.bottom)} :
      {left: r.left, top: r.top, right: r.right, bottom: r.bottom}, null);
    const inter = (a, b) => { const w = Math.min(a.right, b.right) - Math.max(a.left, b.left),
      h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top); return (w > tol && h > tol) ? w * h : 0; };
    const parse = c => { const m = (c || '').match(/[\d.]+/g) || [0, 0, 0, 1]; return [+m[0], +m[1], +m[2], m[3] === undefined ? 1 : +m[3]]; };
    const lum = ([r, g, b]) => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
      return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
    const opacityOf = e => { let o = 1; for (let a = e; a && a.nodeType === 1; a = a.parentElement) o *= parseFloat(getComputedStyle(a).opacity); return o; };
    const visibleBox = e => { if (!e.getClientRects().length) return false; const r = e.getBoundingClientRect();
      const cs = getComputedStyle(e); return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && opacityOf(e) > 0.001; };
    const kept = keep => (keep || []).map(k => ({left: k[0], top: k[1], right: k[0] + k[2], bottom: k[1] + k[3]}));
    const keepouts = kept(opt.keepout);

    const texts = [];
    let floorHits = 0;
    let idx = 0;
    for (const el of textEls) {
      const cs = getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden') continue;
      const rs = textRects(el); const u = union(rs); if (!u) continue;
      const i = idx++;
      el.setAttribute('data-ueh-t', String(i));
      const fs = parseFloat(cs.fontSize);
      let scale = 1;
      for (let a = el; a && a !== document.documentElement; a = a.parentElement) {
        const t = getComputedStyle(a).transform;
        if (t && t !== 'none') { const m = new DOMMatrix(t); scale *= Math.sqrt(m.a * m.a + m.b * m.b); }
      }
      const fpx = fs * scale;
      const large = fpx >= 24 || (fpx >= 18.66 && parseInt(cs.fontWeight) >= 700);
      const info = {i, where: whereOf(el), rect: [u.left, u.top, u.right, u.bottom].map(v => +v.toFixed(1)),
                    color: parse(cs.color), fontPx: +fpx.toFixed(2), large, css: null};
      texts.push(info);
      if (floorPx && fs <= floorPx + 0.5) floorHits++;

      // 1 판 밖 / 2 안전 여백 / 금지 구역
      if (u.left < -tol || u.top < -tol || u.right > W + tol || u.bottom > H + tol)
        add('out_of_page', el, Math.max(-u.left, -u.top, u.right - W, u.bottom - H), 0);
      else if (!only && safe && (u.left < safe - tol || u.top < safe - tol || u.right > W - safe + tol || u.bottom > H - safe + tol))
        add('safe_area', el, Math.max(safe - u.left, safe - u.top, u.right - (W - safe), u.bottom - (H - safe)), safe);
      if (!only) for (const k of keepouts) if (inter(u, k) > 0) { add('keepout', el, inter(u, k)); break; }
      // 3 자기 상자 잘림(overflow 숨김·줄임표·line-clamp)
      // 시작 쪽(위·왼쪽) 넘침은 scrollHeight에 들어가지 않는다(flex-end·rtl) — 글자 상자와 자기 상자를 직접 견준다.
      // 위쪽 허용치는 글자 크기의 30%(줄 간격이 좁으면 글자 머리가 상자 위로 조금 나오는 것은 넘침이 아니다)
      const er = el.getBoundingClientRect();
      const upTol = Math.max(2, fs * 0.3);
      const upOver = Math.max(er.top - u.top - upTol, er.left - u.left - 1);
      if (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1) {
        if (cs.overflow !== 'visible' || cs.textOverflow === 'ellipsis' || (cs.webkitLineClamp && cs.webkitLineClamp !== 'none'))
          add('clipped', el, Math.max(el.scrollWidth - el.clientWidth, el.scrollHeight - el.clientHeight));
      }
      if (cs.display !== 'inline' && cs.overflow !== 'visible' && upOver > 0)
        add('clipped', el, upOver + Math.min(upTol, 1));
      // 3b 넘친 글(overflow visible) — 인라인 요소는 글자 상자가 곧 자기 상자라 블록만 본다
      if (cs.display !== 'inline') {
        if (u.right > er.right + 1 || u.bottom > er.bottom + 1 || u.left < er.left - 1 || er.top - u.top > upTol)
          add('text_spills', el, Math.max(u.right - er.right, u.bottom - er.bottom, er.left - u.left, er.top - u.top));
      }
      // 4 조상 overflow 클립에 잘림
      for (let a = el.parentElement; a && a !== document.documentElement; a = a.parentElement) {
        const acs = getComputedStyle(a); if (acs.overflow === 'visible' && acs.clipPath === 'none') continue;
        const ar = a.getBoundingClientRect();
        if (u.left < ar.left - tol || u.top < ar.top - tol || u.right > ar.right + tol || u.bottom > ar.bottom + tol) {
          add('clipped_by_ancestor', el, Math.max(ar.left - u.left, ar.top - u.top, u.right - ar.right, u.bottom - ar.bottom)); break; }
      }
      // 투명 글(D18): 조상 opacity 곱 0 또는 글자색 알파 0
      const op = opacityOf(el);
      if (op < 0.01 || info.color[3] < 0.01) add('invisible', el, op);
      // 가림(D3·D12) — pointer-events를 켠 상태로 맨 위 요소 확인
      let hidden = 0, probes = 0;
      for (const q of rs) for (const [fx, fy] of [[.5, .5], [.15, .5], [.85, .5]]) {
        const x = q.left + q.width * fx, y = q.top + q.height * fy; if (x < 0 || y < 0 || x >= W || y >= H) continue; probes++;
        const top = document.elementFromPoint(x, y);
        if (top && !(top === el || el.contains(top) || top.contains(el)) && !top.hasAttribute('data-ueh-check')) hidden++;
      }
      if (hidden) add('occluded', el, hidden, probes);
      if (only) continue;
      // 5 글자 크기(조상 transform 배율 반영)
      if (minFont && fpx < minFont - 0.01) add('font_small', el, fpx, minFont);
      // 6 어절 중간 줄바꿈
      for (const n of el.childNodes) if (n.nodeType === 3 && n.nodeValue.trim()) {
        const s = n.nodeValue; let prevTop = null, prevH = 0;
        for (let k = 0; k < s.length; k++) {
          const r = document.createRange(); r.setStart(n, k); r.setEnd(n, k + 1); const q = r.getClientRects()[0]; if (!q) continue;
          if (prevTop !== null && q.top > prevTop + Math.max(q.height, prevH) * 0.5) {
            const a = s[k - 1], b = s[k];
            if (a && b && !/\s/.test(a) && !/\s/.test(b) && /[가-힣0-9A-Za-z]/.test(a) && /[가-힣0-9A-Za-z]/.test(b)) add('midword_break', el, k);
          }
          prevTop = q.top; prevH = q.height;
        }
      }
      // 7 filter·backdrop-filter(글자까지 래스터로 구움 — 2-5 계약 6)
      for (let a = el; a && a !== document.documentElement; a = a.parentElement) {
        const acs = getComputedStyle(a);
        if ((acs.filter && acs.filter !== 'none') || (acs.backdropFilter && acs.backdropFilter !== 'none')) { add('filter', el); break; }
      }
      // 8 CSS 대비(단색 배경일 때만, 배경 이미지·그라디언트는 화소 대비로)
      let bg = null, unknown = false;
      for (let a = el; a && a.nodeType === 1; a = a.parentElement) { const acs = getComputedStyle(a);
        if (acs.backgroundImage && acs.backgroundImage !== 'none') { unknown = true; break; }
        const c = parse(acs.backgroundColor); if (c[3] > 0.99) { bg = c; break; } }
      if (!bg && !unknown) bg = [255, 255, 255, 1];
      if (bg) {
        const L1 = lum(info.color), L2 = lum(bg); const cr = (Math.max(L1, L2) + 0.05) / (Math.min(L1, L2) + 0.05);
        info.css = +cr.toFixed(2);
        const need = large ? 3 : 4.5;
        if (cr < need && op >= 0.01) add('contrast_css', el, cr, need);
      }
    }

    // 9 겹침: 서로 다른 블록(data-role·data-slot) 사이 글자 줄 상자·그림 상자 교차
    const textSet = new Set(textEls);
    const blocks = [...document.querySelectorAll('[data-role],[data-slot]')].filter(b => !SKIP_ROLES.has(b.dataset.role || ''));
    const GFX = /^(IMG|SVG|CANVAS)$/i;
    const shape = b => {
      const rs = [];
      const take = e => { if (textSet.has(e)) { if (getComputedStyle(e).visibility !== 'hidden') rs.push(...textRects(e)); }
        else if (GFX.test(e.tagName) && !(e.parentElement && e.parentElement.closest('svg'))) { const r = e.getBoundingClientRect(); if (r.width && r.height) rs.push(r); } };
      take(b); b.querySelectorAll('*').forEach(take);
      return rs;
    };
    const shapes = blocks.map(shape);
    for (let i = 0; i < blocks.length; i++) for (let j = i + 1; j < blocks.length; j++) {
      const A = blocks[i], B = blocks[j]; if (A.contains(B) || B.contains(A)) continue;
      let area = 0; for (const p of shapes[i]) for (const q of shapes[j]) area += inter(p, q);
      if (area > 4) add('overlap', A, area, null, whereOf(A) + '/' + whereOf(B));
    }

    // 9b 그림 요소: 판 밖·안전 여백
    document.querySelectorAll('img, svg').forEach(e => {
      if (e.parentElement && e.parentElement.closest('svg')) return;
      if (e.closest('[data-role="deco"],[data-role="background"],[data-role="decoration"]')) return;
      const r = e.getBoundingClientRect(); if (!r.width || !r.height) return;
      if (r.left < -tol || r.top < -tol || r.right > W + tol || r.bottom > H + tol) add('image_out_of_page', e, Math.max(-r.left, -r.top, r.right - W, r.bottom - H), 0);
      else if (!only && safe && (r.left < safe - tol || r.top < safe - tol || r.right > W - safe + tol || r.bottom > H - safe + tol)) add('image_safe_area', e, null, safe);
      if (!only) for (const k of keepouts) if (inter(r, k) > 0) { add('keepout', e, inter(r, k)); break; }
    });
    // 10 SVG 글자(정제기가 지우지만 사용자 원문·틀 대비)
    document.querySelectorAll('svg text').forEach(t => { const s = t.ownerSVGElement; const vb = s && s.viewBox && s.viewBox.baseVal; let bb;
      try { bb = t.getBBox(); } catch (e) { return; }
      if (vb && vb.width && (bb.x < vb.x || bb.y < vb.y || bb.x + bb.width > vb.x + vb.width || bb.y + bb.height > vb.y + vb.height)) add('svg_text_outside', t); });
    // 11 쪽 넘침(문서·최상위 쪽 상자)
    const root = document.querySelector('main') || document.body;
    if (doc.scrollWidth > W + 1 || doc.scrollHeight > H + 1) add('page_overflow', root, Math.max(doc.scrollWidth - W, doc.scrollHeight - H), 0, 'page');
    else if (root.scrollWidth > root.clientWidth + 1 || root.scrollHeight > root.clientHeight + 1) {
      const rcs = getComputedStyle(root);
      if (rcs.overflow !== 'visible') add('page_overflow', root, Math.max(root.scrollWidth - root.clientWidth, root.scrollHeight - root.clientHeight), 0, 'page');
    }

    if (!only) {
      // 12 슬롯·표식 자리가 그려지는지(D17: innerText는 숨은 요소 글도 돌려줌 → getClientRects로)
      const optional = new Set(opt.optionalSlots || []);
      for (const k of (opt.slots || [])) {
        const els = document.querySelectorAll(`[data-slot="${k}"]`);
        if (!els.length) { if (!optional.has(k)) add('slot_missing', null, 0, 1, 'slot:' + k); continue; }
        if (els.length > 1) add('slot_count', null, els.length, 1, 'slot:' + k);
        els.forEach(e => { if (!visibleBox(e) && !optional.has(k)) add('slot_hidden', e); });
      }
      document.querySelectorAll('[data-fact]').forEach(e => { if (!visibleBox(e)) add('slot_hidden', e); });
      // 13 의사 요소 글(D11 — DOM에 없어 위치를 못 잼, 정보만)
      let pseudo = 0;
      document.querySelectorAll('body *').forEach(e => { for (const p of ['::before', '::after']) {
        const c = getComputedStyle(e, p).content; if (c && c !== 'none' && c !== 'normal' && /^["'].*\S.*["']$/.test(c)) { pseudo++; add('pseudo_text', e); } } });
      // 14 로고·QR 크기
      document.querySelectorAll('[data-slot="logo"]').forEach(e => { if (!visibleBox(e)) return;
        const g = e.querySelector('img,svg') || e; const r = g.getBoundingClientRect();
        if (opt.minLogoPx && r.height < opt.minLogoPx - tol) add('logo_small', e, r.height, opt.minLogoPx); });
      document.querySelectorAll('[data-slot="qr"]').forEach(e => { if (!visibleBox(e)) return;
        const s = e.querySelector('svg'); const r = (s || e).getBoundingClientRect();
        let mod = null, side = r.width;
        const vb = s && s.viewBox && s.viewBox.baseVal;
        if (vb && vb.width) { mod = r.width / vb.width; side = mod * (vb.width - 2 * (opt.qrBorder || 0)); }
        if (opt.qrMinPx && side < opt.qrMinPx - tol) add('qr_small', e, side, opt.qrMinPx);
        if (mod !== null && opt.minModulePx && mod < opt.minModulePx - 0.01) add('qr_module', e, mod, opt.minModulePx); });
      // 15 빈 공간(정보, 휴리스틱): 내용 면적 비율과 가장 큰 빈 가로띠
      const boxes = [];
      for (const t of texts) boxes.push(t.rect);
      document.querySelectorAll('[data-slot] svg,[data-slot] img,[data-slot="logo"],[data-slot="qr"]').forEach(e => {
        const r = e.getBoundingClientRect(); if (r.width && r.height) boxes.push([r.left, r.top, r.right, r.bottom]); });
      if (boxes.length && (opt.emptyFill || opt.emptyBand)) {
        let area = 0; for (const b of boxes) area += Math.max(0, Math.min(b[2], W) - Math.max(b[0], 0)) * Math.max(0, Math.min(b[3], H) - Math.max(b[1], 0));
        const fill = area / (W * H);
        const ys = boxes.map(b => [Math.max(0, b[1]), Math.min(H, b[3])]).sort((a, b) => a[0] - b[0]);
        let gap = ys.length ? ys[0][0] : H, end = ys.length ? ys[0][1] : 0;
        for (const [a, b] of ys) { if (a > end) gap = Math.max(gap, a - end); end = Math.max(end, b); }
        gap = Math.max(gap, H - end);
        const band = gap / H;
        if (opt.emptyBand && band >= opt.emptyBand) add('empty_area', root, band, opt.emptyBand, 'page');
        else if (opt.emptyFill && fill < opt.emptyFill) add('empty_area', root, fill, opt.emptyFill, 'page');
      }
    }
    return {W, H, issues, texts, floorHits, textCount: texts.length};
  } finally {
    pe.remove();
  }
};
true;
