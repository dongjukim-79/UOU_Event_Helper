"""글자 맞춤 스크립트(docs/stage3-design.md 3-1 '글자 맞춤', 3-3 '칸 표기').

템플릿 안에서 바로 돌지 않는다. html_to_pdf가 글꼴 로드를 확인한 뒤 `evaluate="window.__fit()"`로 부른다
(대체 글꼴 폭으로 잰 값이 되지 않게, 5장 3번).

HTML 칸: `class="fit"`(inline-block, nowrap) 요소. 너비 기준은 가장 가까운 `[data-fit-box]`의 안쪽 너비.
  넘치면 글자를 줄이고(하한 data-min, 기본 0.6배), 하한에서도 넘치면 가로 압축(scaleX)한다.
SVG 칸: `<text class="fit" data-max="너비(사용자 단위)">`. 넘칠 때만 글자를 줄이고, 하한에서도 넘치면
  textLength + lengthAdjust로 압축한다(짧은 이름까지 늘어나 자간이 벌어지지 않게 — 실측).

돌려주는 값: data-fit-id가 있는 칸만 [{id, font_ratio, scale_x}] (이름 없음 — id는 'a_xxx:name' 꼴).
"""
from __future__ import annotations

FIT_JS = r"""
window.__fit = function () {
  const out = [];
  const record = (el, fontRatio, scaleX) => {
    const id = el.getAttribute('data-fit-id');
    if (id) out.push({id: id, font_ratio: Math.round(fontRatio * 1000) / 1000,
                      scale_x: Math.round(scaleX * 1000) / 1000});
  };
  // ---- HTML 칸 ----
  document.querySelectorAll('.fit:not(text)').forEach(el => {
    if (!el.textContent.trim()) return;
    const box = el.closest('[data-fit-box]') || el.parentElement;
    const cs = getComputedStyle(box);
    const max = box.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
    const base = parseFloat(getComputedStyle(el).fontSize);
    const minRatio = parseFloat(el.getAttribute('data-min') || '0.6');
    let fs = base;
    const width = () => el.getBoundingClientRect().width;
    // 큰 걸음으로 먼저 줄이고 0.25px 걸음으로 맞춘다(100장도 빨리 끝나게)
    if (width() > max) {
      fs = Math.max(base * minRatio, base * max / width());
      el.style.fontSize = fs + 'px';
      while (width() > max && fs > base * minRatio) {
        fs = Math.max(base * minRatio, fs - 0.25);
        el.style.fontSize = fs + 'px';
      }
    }
    let k = 1;
    const w = width();
    if (w > max + 0.5) {
      k = max / w;
      // 넘친 칸은 줄 상자 왼쪽에서 시작한다(가운데 정렬이 안 먹음) → 왼쪽 기준으로 눌러야 칸 안에 맞는다
      el.style.transform = 'scaleX(' + k + ')';
      el.style.transformOrigin = 'left center';
      el.setAttribute('data-squeezed', k.toFixed(3));
    }
    record(el, fs / base, k);
  });
  // ---- SVG 칸 ----
  document.querySelectorAll('text.fit').forEach(el => {
    if (!el.textContent.trim()) return;
    const max = parseFloat(el.getAttribute('data-max'));
    if (!(max > 0)) return;
    const base = parseFloat(el.getAttribute('font-size'));
    const minRatio = parseFloat(el.getAttribute('data-min') || '0.7');
    let fs = base;
    let len = el.getComputedTextLength();
    if (len > max) {
      fs = Math.max(base * minRatio, base * max / len);
      el.setAttribute('font-size', fs.toFixed(3));
      len = el.getComputedTextLength();
    }
    let k = 1;
    if (len > max + 0.05) {
      k = max / len;
      el.setAttribute('textLength', max.toFixed(3));
      el.setAttribute('lengthAdjust', 'spacingAndGlyphs');
    }
    record(el, fs / base, k);
  });
  return out;
};
"""

CALL = "window.__fit()"
