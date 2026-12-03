"""UOU 디자인(DESIGN-UOU.md) MD → 단일 HTML 변환기.

사용:
  python3 uou_fonts.py 원고.md [그림.py] > fonts.css
  python3 uou_md2html.py 원고.md 결과.html fonts.css "머리 위 작은 제목" "브라우저 탭 제목" [그림.py]
- 그림.py: 한글 폭 때문에 어긋나는 상자 그림(```코드 블록```)을 HTML 도식으로 바꾸는 목록
  FIGS = [(정규식, HTML), ...]  — 예: 교내문서RAG_진행방법/.build/figs.py
- 그림.py를 안 주면 멘토링 문서용 기본 그림 2개를 찾는다(없으면 그냥 지나감).
"""
import re, sys, html
import markdown
src, dst = sys.argv[1], sys.argv[2]
fonts_css = open(sys.argv[3], encoding="utf-8").read() if len(sys.argv) > 3 else ""
KICKER = sys.argv[4] if len(sys.argv) > 4 else "UWIN AI 멘토링 · 문서 MD 변환"
PAGE_TITLE = sys.argv[5] if len(sys.argv) > 5 else "문서 MD 변환 진행방법"
FIGS = sys.argv[6] if len(sys.argv) > 6 else ""
text = open(src, encoding="utf-8").read()
# 머리 인용(작성자 줄)을 따로 뽑아 표지로
title = re.search(r"^# (.+)$", text, re.M).group(1)
text = re.sub(r"^# .+\n", "", text, count=1)
mm = re.match(r"\s*((?:> .*\n)+)", text)
meta_lines = [l[2:] for l in mm.group(1).splitlines()] if mm else []
if mm: text = text[mm.end():]
def inl(t):
    t = html.escape(t)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
meta_html = "".join(f"<div>{inl(l)}</div>" for l in meta_lines)
def _fix_blocks(t):
    """굵은 글씨 줄 등 바로 아래 붙은 목록·표 앞에 빈 줄을 넣는다(Python-Markdown은 빈 줄이 없으면 문단으로 뭉갬)."""
    def kind(l):
        if l.startswith("|"): return "table"
        if re.match(r"^(\s*)([-*]|\d+\.)\s", l): return "list"
        return None
    out, fence = [], False
    for l in t.split("\n"):
        if l.lstrip().startswith("```"): fence = not fence
        if not fence and out and kind(l) and not l.startswith(" ") and out[-1].strip() \
           and not out[-1].lstrip().startswith("```") and kind(out[-1]) != kind(l) \
           and not out[-1].startswith((" ", ">")):
            out.append("")
        out.append(l)
    return "\n".join(out)
text = _fix_blocks(text)
md = markdown.Markdown(extensions=["tables", "fenced_code", "toc", "sane_lists"],
                       extension_configs={"toc": {"toc_depth": "2-3", "slugify": lambda v, s: "s-" + re.sub(r"[^\w가-힣-]+", "-", v).strip("-")}})
body = md.convert(text)
toc = md.toc
# 경고 인용(⚠️ 로 시작) 구분
body = body.replace("<blockquote>\n<p>⚠️", '<blockquote class="warn">\n<p>⚠️')
# 한글 폭 때문에 어긋나는 상자 그림 2개는 HTML 도식으로 교체
FIG_MASK = """<div class="flow">
<div class="step">원본</div><div class="arr">→</div>
<div class="step">kordoc / OCR 결과</div><div class="arr">→</div>
<div class="step hl"><b>① 정규식 마스킹</b><small>1차 · 주민·계좌 등 패턴 있는 것<br>저장 전에 가림</small></div><div class="arr">→</div>
<div class="step">MD·OCR 캐시 저장</div><div class="arr">→</div>
<div class="step hl"><b>② DGX 요약·분류</b><small>2차 · 패턴 없는 것 "의심" 표시<br>→ 사람 확인 전까지 검색 제외</small></div><div class="arr">→</div>
<div class="step">GPU 서버 임베딩 → 색인</div><div class="arr">→</div>
<div class="step hl"><b>③ 검색 결과 출력</b><small>3차(선택) · 전화·이메일까지 가림</small></div>
</div>"""
FIG_WHERE = """<div class="where">
<div class="box"><div class="bt">사용자 PC</div>
<ul><li>MD (마스킹됨) → 조각 나누기</li><li><b>색인 DB</b> (Qdrant 로컬 파일)<br><small>= 조각 본문 + 벡터 + 메타데이터</small></li></ul></div>
<div class="mid"><div>조각 글자 →</div><div>← 벡터 숫자</div></div>
<div class="box"><div class="bt">GPU 서버 <small>(사설망)</small></div>
<ul><li>bge-m3 · bge-reranker-v2-m3<br><small>GPU로 계산만</small></li><li><b>저장하지 않음</b><br><small>본문·벡터를 디스크·로그에 남기지 않음</small></li></ul></div>
</div>
<div class="flow small">
<div class="step">질문</div><div class="arr">→</div><div class="step">질문 벡터 받기 <small>GPU 서버</small></div><div class="arr">→</div>
<div class="step">PC에서 검색</div><div class="arr">→</div><div class="step">상위 20개</div><div class="arr">→</div>
<div class="step">리랭크 받기 <small>GPU 서버</small></div><div class="arr">→</div><div class="step hl"><b>상위 5개</b></div>
</div>"""
if FIGS:
    ns = {}; exec(open(FIGS, encoding="utf-8").read(), ns)
    for pat, fig in ns["FIGS"]:
        body, n = re.subn(pat, lambda m: fig, body, flags=re.S); assert n == 1, ("그림 교체 실패", pat)
else:
    body = re.sub(r'<pre><code>[^<]*?1차: 패턴 있는 것.*?</code></pre>', lambda m: FIG_MASK, body, flags=re.S)
    body = re.sub(r'<pre><code> 사용자 PC.*?</code></pre>', lambda m: FIG_WHERE, body, flags=re.S)
# 표는 가로 스크롤 감싸기
body = re.sub(r"<table>", '<div class="tw"><table>', body).replace("</table>", "</table></div>")
page = f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{PAGE_TITLE}</title>
<style>
{fonts_css}
:root {{
  --primary: #006B3C; --primary-deep: #004D2B; --gray: #58595B; --yellow: #F2A900;
  --ink: #1A1A1A; --body: #222222; --muted-80: #333333; --muted-60: #666666; --muted-40: #999999;
  --hairline: #E5E5E5; --divider: #F0F0F0; --canvas: #FFFFFF; --warm: #F7F7F5; --pearl: #FAFAFA;
  --font: YoonGothic, Pretendard, "Noto Sans KR", "Malgun Gothic", -apple-system, sans-serif;
  --mono: "D2Coding", "Nanum Gothic Coding", ui-monospace, Menlo, Consolas, monospace;
}}
* {{ box-sizing: border-box; }}
html {{ scroll-padding-top: 16px; }}
body {{ margin: 0; background: var(--canvas); color: var(--body); font-family: var(--font);
  font-size: 16px; line-height: 1.7; letter-spacing: -0.3px; word-break: keep-all; overflow-wrap: anywhere; }}
.hero {{ background: var(--primary-deep); color: #fff; }}
.hero .in {{ max-width: 1200px; margin: 0 auto; padding: 64px 32px 48px; }}
.hero .kicker {{ font-size: 13px; font-weight: 600; letter-spacing: -0.26px; color: #D0D0D0; margin-bottom: 12px; }}
.hero h1 {{ font-size: 40px; font-weight: 700; line-height: 1.25; letter-spacing: -0.8px; margin: 0 0 20px; max-width: 900px; }}
.hero .meta {{ font-size: 15px; line-height: 1.7; color: #D0D0D0; }}
.hero .meta code {{ background: rgba(255,255,255,.12); color: #fff; }}
.layout {{ display: grid; grid-template-columns: 240px minmax(0, 1fr); gap: 48px; max-width: 1200px; margin: 0 auto; padding: 48px 32px 96px; }}
nav.toc {{ position: sticky; top: 24px; align-self: start; max-height: calc(100vh - 48px); overflow: auto; font-size: 13px; line-height: 1.5; letter-spacing: -0.26px; }}
nav.toc .label {{ font-weight: 700; color: var(--ink); font-size: 13px; padding-bottom: 8px; border-bottom: 2px solid var(--primary); margin-bottom: 8px; }}
nav.toc ul {{ list-style: none; margin: 0; padding: 0; }}
nav.toc ul ul {{ padding-left: 12px; }}
nav.toc li {{ margin: 2px 0; }}
nav.toc a {{ color: var(--muted-60); text-decoration: none; display: block; padding: 3px 0; }}
nav.toc a:hover {{ color: var(--primary); }}
main {{ min-width: 0; max-width: 820px; }}
h2 {{ font-size: 28px; font-weight: 700; line-height: 1.35; letter-spacing: -0.56px; color: var(--ink); margin: 64px 0 16px; padding-top: 24px; border-top: 1px solid var(--hairline); }}
main > h2:first-child {{ margin-top: 0; padding-top: 0; border-top: none; }}
h3 {{ font-size: 18px; font-weight: 600; line-height: 1.45; letter-spacing: -0.36px; color: var(--ink); margin: 36px 0 10px; }}
h3::before {{ content: ""; display: inline-block; width: 4px; height: 16px; background: var(--primary); margin-right: 8px; vertical-align: -2px; }}
p, ul, ol {{ margin: 10px 0; }}
li {{ margin: 4px 0; }}
a {{ color: var(--primary); text-decoration: none; }}
a:hover {{ color: var(--primary-deep); text-decoration: underline; }}
a:focus-visible {{ outline: 2px solid var(--yellow); outline-offset: 2px; }}
strong {{ font-weight: 700; color: var(--ink); }}
code {{ font-family: var(--mono); font-size: .86em; background: var(--pearl); border: 1px solid var(--divider); padding: 1px 5px; border-radius: 4px; letter-spacing: 0; }}
pre {{ background: var(--pearl); border: 1px solid var(--hairline); border-radius: 8px; padding: 16px; overflow-x: auto; line-height: 1.5; }}
pre code {{ background: none; border: none; padding: 0; font-size: 13px; white-space: pre; }}
.tw {{ overflow-x: auto; margin: 16px 0; border: 1px solid var(--hairline); border-radius: 8px; }}
table {{ border-collapse: collapse; width: 100%; font-size: 15px; line-height: 1.6; letter-spacing: -0.3px; }}
th, td {{ padding: 10px 14px; text-align: left; vertical-align: top; border-bottom: 1px solid var(--hairline); }}
th {{ background: var(--warm); color: var(--ink); font-weight: 600; white-space: nowrap; border-bottom: 2px solid var(--primary); }}
tr:last-child td {{ border-bottom: none; }}
blockquote {{ margin: 16px 0; padding: 14px 18px; background: var(--warm); border-left: 3px solid var(--primary); border-radius: 0 8px 8px 0; }}
blockquote.warn {{ border-left-color: var(--gray); }}
blockquote p {{ margin: 4px 0; }}
hr {{ display: none; }}
.flow {{ display: flex; flex-wrap: wrap; align-items: stretch; gap: 6px; margin: 16px 0; }}
.flow .step {{ background: var(--canvas); border: 1px solid var(--hairline); border-radius: 8px; padding: 8px 12px; font-size: 14px; line-height: 1.45; display: flex; flex-direction: column; justify-content: center; }}
.flow .step small {{ color: var(--muted-60); font-size: 13px; margin-top: 3px; }}
.flow .step.hl {{ border-color: var(--primary); }}
.flow .step.hl b {{ color: var(--primary); font-weight: 600; }}
.flow .arr {{ align-self: center; color: var(--muted-40); }}
.flow.small .step {{ font-size: 13px; padding: 6px 10px; }}
.where {{ display: grid; grid-template-columns: 1fr auto 1fr; gap: 12px; align-items: center; margin: 16px 0 8px; }}
.where .box {{ background: var(--canvas); border: 1px solid var(--hairline); border-radius: 8px; padding: 16px 18px; height: 100%; }}
.where .box:first-child {{ border-top: 3px solid var(--primary); }}
.where .bt {{ font-weight: 600; color: var(--ink); margin-bottom: 6px; }}
.where .bt small, .where li small {{ color: var(--muted-60); font-weight: 400; }}
.where ul {{ margin: 0; padding-left: 18px; font-size: 15px; }}
figure.arch {{ margin: 16px 0; display: grid; gap: 10px; }}
figure.arch .row {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: stretch; }}
figure.arch .node {{ border: 1px solid var(--hairline); border-radius: 8px; padding: 10px 14px; background: var(--canvas); font-size: 14.5px; line-height: 1.5; flex: 1 1 200px; }}
figure.arch .node b {{ color: var(--ink); font-weight: 600; display: block; }}
figure.arch .node small {{ color: var(--muted-60); font-size: 13px; }}
figure.arch .node.src {{ border-top: 3px solid var(--gray); }}
figure.arch .node.out {{ border-top: 3px solid var(--primary); }}
figure.arch .b300 {{ border: 2px solid var(--primary); border-radius: 8px; padding: 12px; background: var(--warm); }}
figure.arch .b300 > .t {{ font-weight: 700; color: var(--primary); font-size: 14px; margin-bottom: 8px; }}
figure.arch .b300 .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 8px; }}
figure.arch .down {{ text-align: center; color: var(--muted-40); font-size: 13px; }}
.where .mid {{ text-align: center; color: var(--primary); font-size: 13px; line-height: 2; white-space: nowrap; }}
@media (max-width: 834px) {{
  .hero .in {{ padding: 40px 16px 32px; }}
  .hero h1 {{ font-size: 28px; letter-spacing: -0.56px; }}
  .layout {{ grid-template-columns: 1fr; gap: 0; padding: 24px 16px 64px; }}
  nav.toc {{ position: static; max-height: none; margin-bottom: 16px; }}
  nav.toc ul ul {{ display: none; }}
  h2 {{ font-size: 22px; letter-spacing: -0.44px; }}
}}
@media (max-width: 640px) {{ .where {{ grid-template-columns: 1fr; }} .where .mid {{ display: flex; justify-content: center; gap: 16px; }} }}
@media print {{
  nav.toc {{ display: none; }} .layout {{ display: block; padding: 0 0 0 0; }}
  .hero {{ -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
  body {{ font-size: 10.5pt; }} h2 {{ break-after: avoid; }} pre, .tw, blockquote, .flow, .where {{ break-inside: avoid; }}
}}
</style>
</head>
<body>
<header class="hero"><div class="in"><div class="kicker">{KICKER}</div><h1>{html.escape(title)}</h1><div class="meta">{meta_html}</div></div></header>
<div class="layout">
<nav class="toc" aria-label="목차"><div class="label">목차</div>{toc}</nav>
<main>
{body}
</main>
</div>
</body>
</html>
"""
open(dst, "w", encoding="utf-8").write(page)
print("ok", len(page))
