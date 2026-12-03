#!/usr/bin/env python3
"""윤고딕(YoonGothic) @font-face CSS 생성기 — DESIGN-UOU.md의 폰트 규칙용.

HTML 하나로 남에게 보내는 문서는 폰트 폴더가 같이 가지 않으므로, 그 문서에 실제로 쓰인
글자만 남긴 woff2를 base64로 넣는다(3MB × 3 → 보통 수십~수백 KB).

사용:
  python3 uou_fonts.py <글자를 뽑을 파일...> > fonts.css       # 부분 추출 + base64 내장(기본)
  python3 uou_fonts.py --link <HTML이 있을 폴더>  > fonts.css   # 폰트 폴더를 상대 경로로 참조(같은 맥에서만 볼 때)

가중치 매핑(DESIGN-UOU.md): 400 → YDYGO135, 600 → YDYGO155, 700 → YDYGO165.
라이선스: 윤고딕 사용권은 UOU 업무용으로 확인됨(2026-11-17). 글꼴 파일은 저장소에 없으니
각자 UOU_CI_font/ 에 넣는다. UOU 업무 문서에만 쓴다.
"""
import base64, io, os, sys
from pathlib import Path

FONT_DIR = Path(__file__).resolve().parent.parent / "UOU_CI_font"
WEIGHTS = {400: "YDYGO135.ttf", 600: "YDYGO155.ttf", 700: "YDYGO165.ttf"}
# 본문에 없어도 늘 넣어 둘 글자(숫자·영문·기본 문장부호)
BASE = "".join(chr(c) for c in range(0x20, 0x7F)) + "·…—–“”‘’「」『』→←↑↓①②③④⑤⑥⑦⑧⑨⑩※○●□■△▲▶◀✓✔"


def subset_woff2(ttf: Path, text: str) -> bytes:
    from fontTools import subset
    opts = subset.Options()
    opts.flavor = "woff2"
    opts.layout_features = ["*"]
    opts.name_IDs = ["*"]
    opts.notdef_outline = True
    font = subset.load_font(str(ttf), opts)
    sub = subset.Subsetter(opts)
    sub.populate(text=text)
    sub.subset(font)
    buf = io.BytesIO()
    subset.save_font(font, buf, opts)
    return buf.getvalue()


def main(argv):
    if len(argv) >= 2 and argv[0] == "--link":
        out_dir = Path(argv[1]).resolve()
        for w, f in WEIGHTS.items():
            rel = os.path.relpath(FONT_DIR / f, out_dir)
            print(f'@font-face {{ font-family: "YoonGothic"; font-weight: {w}; font-display: swap; src: url("{rel}"); }}')
        return
    if not argv:
        sys.exit(__doc__)
    text = BASE + "".join(Path(p).read_text(encoding="utf-8", errors="ignore") for p in argv)
    text = "".join(sorted(set(text)))
    total = 0
    for w, f in WEIGHTS.items():
        data = subset_woff2(FONT_DIR / f, text)
        total += len(data)
        b64 = base64.b64encode(data).decode()
        print(f'@font-face {{ font-family: "YoonGothic"; font-weight: {w}; font-display: swap; '
              f'src: url(data:font/woff2;base64,{b64}) format("woff2"); }}')
    print(f"uou_fonts: 글자 {len(text)}종, woff2 합계 {total/1024:.0f}KB", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1:])
