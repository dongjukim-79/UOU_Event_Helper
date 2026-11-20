"""4단계 판형 틀 렌더 시험 도우미(자산(S) 갈래). 지어낸 행사만 쓴다.

엔진(R)의 껍데기·측정 스크립트와 별개로, 틀이 **토큰만으로** 10판형에 그려지고 간단한 맞춤 고리
(--fs-scale 8%씩, 최대 8걸음)로 판 안에 들어가는지 잰다. 토큰 값은 설계 2-2 표 그대로다.
"""
from __future__ import annotations

from pathlib import Path

from app.contracts import PromoSettings
from app.promo import formats as pf
from app.promo import qr as pq
from app.promo import signature as sg
from app.promo import templates as tpl

# 설계 9장 맞춤 고리 10판형
FORMAT_IDS = ("a4_p", "a4_l", "a3_p", "a3_l", "w16x9", "t9x16",
              "bn_5000x900", "bn_600x1800", "bn_700x1500", "bn_3600x1800")

FS_STEPS = {"hero": 11, "display": 7, "title": 4.5, "lead": 3.2, "body": 2.4, "caption": 1.8, "min": 1.6}
TOKEN_CSS = (
    ":root{--fs-scale:1;--font:sans-serif;--w-regular:400;--w-semibold:600;--w-bold:700;"
    "--c-primary:#006B3C;--c-primary-deep:#004D2B;--c-primary-light:#2E8B57;--c-accent:#F2A900;"
    "--c-gray:#58595B;--c-ink:#1A1A1A;--c-body:#222222;--c-canvas:#FFFFFF;--c-canvas-warm:#F7F7F5;"
    "--c-on-dark:#FFFFFF;--radius:calc(var(--u) * 0.5);"
    + "".join(f"--sp-{n}:calc(var(--u) * {n});" for n in range(1, 9))
    + "".join(f"--fs-{k}:max(calc({v} * var(--u) * var(--fs-scale)),var(--fs-floor));" for k, v in FS_STEPS.items())
    + "}html,body{margin:0;padding:0}"
)

SAMPLE_VARIANT = """<style>:root{--t-bg:var(--c-canvas);--t-fg:var(--c-ink);--t-accent:var(--c-primary);--t-deco:bar}
.hero{font-size:var(--fs-hero)}</style>
<main data-role="poster">
  <div data-role="deco"><svg viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/></svg></div>
  <p data-role="eyebrow" class="kicker">교직원과 학생이 함께하는</p>
  <h1 data-role="title" class="hero"><span class="ai" data-em>AI</span> 활용 사례<br>{{행사명}}</h1>
  <p data-role="subtitle">현장에서 바로 쓰는 <strong>업무 자동화</strong> 이야기</p>
  <div data-role="facts"><p>{{일시}} {{시간}}</p><p>{{장소}}</p><p>{{대상}}</p><p>{{신청}}</p><p>{{문의}}</p></div>
  <div data-role="program">{{식순표}}</div>
  <p data-role="cta">지금 신청하세요</p>
  <div data-slot="qr"></div>
  <p data-role="host">{{주최}}</p>
  <div data-slot="logo"></div>
</main>"""

SAMPLE_FACTS = {
    "행사명": "가상01 성과 공유회",
    "일시": "2026. 12. 3.(목)",
    "시간": "14:00 ~ 17:00",
    "장소": "가상관 1층 대강당",
    "대상": "교직원·대학원생",
    "주최": "주최 가상01처",
    "신청": "온라인 신청",
    "문의": "052-000-0000",
}
SAMPLE_PROGRAM = (
    "<table><tbody>"
    "<tr><td>14:00</td><td>개회</td></tr><tr><td>14:10</td><td>사례 발표</td></tr>"
    "<tr><td>15:30</td><td>휴식</td></tr><tr><td>15:50</td><td>토론</td></tr><tr><td>16:50</td><td>폐회</td></tr>"
    "</tbody></table>"
)
QR_URL = "https://forms.gle/AbCdEfGh1234567"

MEASURE_JS = r"""
() => {
  const main = document.querySelector('main.ft');
  const W = main.getBoundingClientRect().width, H = main.getBoundingClientRect().height, tol = 0.75;
  const issues = [];
  const items = [...main.children].filter(e => !e.classList.contains('ft-deco'));
  const box = e => e.getBoundingClientRect();
  const out = r => r.left < -tol || r.top < -tol || r.right > W + tol || r.bottom > H + tol;
  // 글자 줄 상자(직접 텍스트 노드)
  const walker = document.createTreeWalker(main, NodeFilter.SHOW_TEXT);
  const textBoxes = [];
  while (walker.nextNode()) {
    const n = walker.currentNode; if (!n.nodeValue.trim() || n.parentElement.closest('svg')) continue;
    const r = document.createRange(); r.selectNodeContents(n);
    for (const q of r.getClientRects()) if (q.width > 0 && q.height > 0) {
      const item = items.find(it => it.contains(n.parentElement));
      textBoxes.push({q, item});
      if (out(q)) issues.push('out:' + (item ? item.className : '?'));
    }
  }
  for (const it of items) {
    const r = box(it);
    if (out(r)) issues.push('item_out:' + it.className);
    if (it.scrollHeight > it.clientHeight + 1 || it.scrollWidth > it.clientWidth + 1) issues.push('overflow:' + it.className);
  }
  for (let i = 0; i < items.length; i++) for (let j = i + 1; j < items.length; j++) {
    const a = box(items[i]), b = box(items[j]);
    const w = Math.min(a.right, b.right) - Math.max(a.left, b.left), h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
    if (w > tol && h > tol) issues.push('overlap:' + items[i].className + '|' + items[j].className);
  }
  for (const t of textBoxes) {   // 글자가 자기 칸 밖으로 나가 다른 칸과 겹치는가
    for (const it of items) if (it !== t.item) {
      const b = box(it);
      const w = Math.min(t.q.right, b.right) - Math.max(t.q.left, b.left), h = Math.min(t.q.bottom, b.bottom) - Math.max(t.q.top, b.top);
      if (w > tol && h > tol) { issues.push('text_overlap:' + (t.item ? t.item.className : '?') + '|' + it.className); break; }
    }
  }
  const qr = main.querySelector('[data-slot="qr"] svg');
  const logo = main.querySelector('[data-slot="logo"] img');
  const req = {};
  for (const [k, sel] of [['title', '[data-role="title"]'], ['일시', '[data-line="일시"]'], ['장소', '[data-line="장소"]']]) {
    const e = main.querySelector(sel); req[k] = !!e && box(e).height > 0 && !out(box(e));
  }
  req.logo = !!logo && box(logo).height > 0 && !out(box(logo));
  return {W, H, issues: [...new Set(issues)], req,
          qr_px: qr ? box(qr).width : null, logo_h_px: logo ? box(logo).height : null,
          logo_complete: logo ? (logo.complete && logo.naturalWidth > 0) : null};
}
"""
BAD = ("out:", "item_out:", "overflow:", "overlap:", "text_overlap:")


def build(fid: str, variant: str = SAMPLE_VARIANT, *, dark: bool = False, settings: PromoSettings | None = None,
          include: dict[str, bool] | None = None):
    fmt = pf.get_format(fid, settings)
    v = variant
    if dark:
        v = v.replace("--t-bg:var(--c-canvas);--t-fg:var(--c-ink);--t-accent:var(--c-primary)",
                      "--t-bg:var(--c-primary);--t-fg:var(--c-on-dark);--t-accent:var(--c-accent)")
    sig = sg.choose("교무처").signature
    doc = tpl.assemble(v, fmt, signature=sig, qr=pq.make_qr(QR_URL), facts=SAMPLE_FACTS,
                       program_html=SAMPLE_PROGRAM, settings=settings, include=include)
    return fmt, doc, tpl.page_document(doc, fmt, extra_head=TOKEN_CSS)


def render_frames(variant: str, fids, *, shots: Path | None = None, dark: bool = False, max_steps: int = 8):
    from playwright.sync_api import sync_playwright

    from app.exporter.pdf import find_browser
    info = find_browser()
    rows = []
    with sync_playwright() as p:
        kw = {} if info.how == "playwright-chromium" else {"channel": info.how}
        b = p.chromium.launch(**kw)
        for fid in fids:
            fmt, doc, html = build(fid, variant, dark=dark)
            w, h = pf.page_px(fmt)
            ctx = b.new_context(viewport={"width": int(round(w)), "height": int(round(h))},
                                device_scale_factor=min(1.0, 1600 / max(w, h)))
            page = ctx.new_page()

            def route(r):
                name = r.request.url.rsplit("/", 1)[-1]
                path = sg.asset_path(name)
                if path is None:
                    return r.abort()
                return r.fulfill(path=str(path), content_type="image/svg+xml")

            page.route("**/assets/logo/*", route)
            page.route("http://frame.test/", lambda r: r.fulfill(body=html, content_type="text/html; charset=utf-8"))
            page.goto("http://frame.test/")
            page.wait_for_load_state("load")
            scale, steps = 1.0, 0
            m = page.evaluate(MEASURE_JS)
            while any(i.startswith(BAD) for i in m["issues"]) and steps < max_steps:
                steps += 1
                scale *= 0.92
                page.evaluate(f"document.documentElement.style.setProperty('--fs-scale','{scale:.5f}')")
                m = page.evaluate(MEASURE_JS)
            if shots is not None:
                page.screenshot(path=str(shots / f"frame_{fid}{'_dark' if dark else ''}.png"))
            ctx.close()
            unit_per_px = 1 / pf.MM_PX if fmt.unit == "mm" else 1.0
            q = doc.qr
            qr_side = m["qr_px"] * q.modules / q.total * unit_per_px if (m["qr_px"] and q) else None
            rows.append(dict(format_id=fid, frame=doc.frame, steps=steps, scale=round(scale, 4),
                             issues=m["issues"], req=m["req"], omitted=doc.omitted, qr_side=qr_side,
                             qr_min=fmt.qr_min, unit=fmt.unit, modules=q.modules if q else None,
                             logo_h=(m["logo_h_px"] or 0) * unit_per_px, short=min(fmt.w, fmt.h),
                             logo_complete=m["logo_complete"], logo_white=doc.logo.white if doc.logo else None))
        b.close()
    return rows
