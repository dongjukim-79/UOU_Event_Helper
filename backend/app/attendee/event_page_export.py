"""행사 소개 페이지 — HTML 내보내기판·로컬 미리보기·주소 확인·.ics(docs/event-page-design.md 5-1·5-5·7장, 부록 A-3·A-4).

화면 틀은 하나다(E1). 웹 앱판은 `Page.html`의 JS가 ctx로 DOM을 짓지만, HTML 판은 **Python이 같은 구간 순서(2-1)로
미리 그린 정적 마크업**을 넣는다(7-1). 그래서 JS가 꺼져 있어도 본문과 신청 링크가 보인다. JS는 `Page.html`에서
잘라 온 공유 조각(`// info-js:start … end`)의 `applyInfoState(document, I, nowMs)`가 상태 배지·버튼·띠(2-2)와
열림 기간(7-4)만 고친다. 판정은 그 함수 한 곳에만 있고, 이 파일은 판정하지 않는다(5-1 '판정은 한 곳').

- **조각**(`page_fragments`): `Page.html` 안 `/* root:start */`·`/* info-css:start */`·`// info-js:start` 표식으로
  감싼 조각을 잘라 쓴다. 표식이 없으면 `PageFragmentMissing` — 조용히 빈 화면을 내지 않는다.
- **id**(부록 A-3): `info-badge`·`info-banner`·`info-when`·`info-cal`·`info-cta-hero`·`info-cta-mid`(구간째)·
  `info-cta-bar`·`info-apply-line`·`info-full`·`info-ended`. class는 `Page.html` 소개 CSS(`.ip-*`)와 같다.
- **모든 글은 html 이스케이프**, 링크는 `https://`만 넣는다(아니면 링크를 빼고 글만). 부트스트랩 JSON은 `</`를
  이스케이프한다.
- **넣지 않는 것**(7-1): 소개 페이지 page_id·공개 토큰, 관리 열쇠, 서버 코드. 넣는 예외는 신청 버튼의 모집 공개
  주소(비밀 아님)와 행사 표식 `export_marker`뿐이다. 내보내기 직전에 소개 page_id·토큰이 글에 없는지 다시 본다.
- **내보내기**(`export`): `outputs/event_page/export/행사소개_<날짜>/` 에 `index.html`·`banner-<해시8>.jpg`
  (`promo.web_banner`)·`event.ics`·`README.txt`와 같은 이름의 zip. meta(EventPageMeta)에 해시·시각·일시·장소 사본
  (9장 알림 초안용 — 이미 공개된 문자열, '값 없음' 원칙의 예외)을 적는다.
- **미리보기**(`render_preview`): 같은 `render_html`로 그린다(5-5). 미리보기 시각으로 상태를 고르고, 위에
  "실제 웹 앱 화면 위쪽에는 구글 안내 띠가 붙습니다…"를 적는다. view=desktop|mobile은 폭만 다르다.
- **주소 확인**(`verify`): 사람이 [확인]을 누를 때만 https GET 한 번(10초, 1MB 상한)으로 `<meta name="ueh-event">`
  값을 표식과 비교한다(7-2). 이 모듈의 유일한 바깥 접속이다.

값(연락처 등)은 로그·예외 문구에 넣지 않는다.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import re
import secrets
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from app.contracts import EventPageInputs, EventPageMeta, Finding
from app.events.schema import WEEKDAYS_KO, Event
from app.events.store import KST, atomic_write_text, now_kst

MODULE = "event_page"
PAGE_HTML = Path(__file__).resolve().parent / "gas" / "Page.html"
EXPORT_DIR = "export"
FOLDER_PREFIX = "행사소개_"
VISIBLE_AFTER_END = timedelta(days=30)        # E3: 종료 + 30일(visible_until 기본값)
NEW_NOTICE_DAYS = 7                           # 2-1: 최근 7일 알림은 '새'
VERIFY_TIMEOUT_S = 10.0
VERIFY_MAX_BYTES = 1024 * 1024
MARKER_BYTES = 12                             # export_marker: base64url 16자(page_id가 아님, 7-2)
ICS_NAME = "event.ics"
README_NAME = "README.txt"
OG_STATUS_WHEN = {"연기": "일정 추후 안내", "취소": "취소된 행사"}   # og:description 일시 자리(행사 상태)
INDEX_NAME = "index.html"

CHECK_TEXT = ("울산대학교 {dept} {title} 안내 페이지입니다. 이 주소가 맞는지는 부서 공지(공문·홈페이지)에 실린 주소와 "
              "비교하거나 {contact}{ro} 확인하세요.")
PREVIEW_NOTE = "실제 웹 앱 화면 위쪽에는 구글 안내 띠가 붙습니다. 모집 상태는 지금 앱이 아는 값으로 그렸습니다"
CAPACITY_NOTE = "정원이 차면 일찍 마감될 수 있습니다"   # 7-4: HTML 판은 정원 도달을 알 수 없다
ENDED_TEXT = "이 행사 안내는 종료되었습니다"
CANCELED_TEXT = "이 행사는 취소되었습니다"
POSTPONED_TEXT = "이 행사는 일정이 연기되었습니다. 새 일정은 추후 안내합니다"
PAUSED_TEXT = "지금은 이 행사 안내를 잠시 닫았습니다. 다시 열면 같은 주소에서 볼 수 있습니다"
MADE_BY = "이 페이지는 행사도우미로 만들었습니다."
OG_IMAGE_HINT = "올린 주소를 넣으면 카톡 미리보기에 배너가 뜹니다"

# 페이지 전용 자원 제한(정적 파일 — 외부 요청이 나가지 않게). 같은 폴더의 배너·.ics만 쓴다
EXPORT_CSP = ("default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
              "base-uri 'none'; form-action 'none'")
# 조각 밖 기본 규칙(Page.html의 html,body 줄은 조각 밖이라 HTML 판이 따로 넣는다)
BASE_CSS = ("*{box-sizing:border-box}html,body{margin:0;background:var(--bg,#fff);color:var(--fg,#1a1a1a);"
            "-webkit-text-size-adjust:100%}[hidden]{display:none!important}"
            ".ip-hero-img{display:block;width:100%;height:auto;margin:0 0 16px;border-radius:8px}"
            ".ip-preview-note{font-size:13px;color:#5c3d00;background:#fff3cd;padding:8px 12px;margin:0}")
VIEW_CSS = {
    "desktop": "",
    "mobile": ("body{background:#e9ecef}main.ip-main{max-width:390px;background:var(--bg,#fff);min-height:100vh}"
               ".ip-bar{max-width:390px;margin:0 auto}"),
}
View = Literal["desktop", "mobile"]


class PageFragmentMissing(ValueError):
    """Page.html에 공유 조각 표식이 없다(부록 A-3). 화면 판을 올리기 전 상태이거나 표식이 깨졌다."""


class ExportError(ValueError):
    """내보낼 수 없음. findings가 있으면 관문 검사에 걸린 것이다(API 409/422)."""

    def __init__(self, message: str, findings: list[Finding] | None = None, status: int = 409,
                 code: str = "export_gate"):
        super().__init__(message)
        self.findings = list(findings or [])
        self.status = status
        self.code = code


# ---- Page.html 공유 조각(부록 A-3) ------------------------------------------------------

@dataclass(frozen=True)
class PageFragments:
    root: str                 # :root{…} 줄
    info_css: str             # 소개 화면 CSS
    js: str                   # infoState·applyInfoState

    @property
    def css(self) -> str:
        return self.root.strip() + "\n" + self.info_css.strip()


_FRAGMENT_MARKS: dict[str, tuple[str, str]] = {
    "root": ("/* root:start */", "/* root:end */"),
    "info-css": ("/* info-css:start */", "/* info-css:end */"),
    "info-js": ("// info-js:start", "// info-js:end"),
}


def _cut(text: str, name: str) -> str:
    start, end = _FRAGMENT_MARKS[name]
    i = text.find(start)
    if i < 0:
        raise PageFragmentMissing(f"Page.html에 '{start}' 표식이 없습니다 — 소개 화면 조각이 들어간 판인지 확인하세요.")
    j = text.find(end, i + len(start))
    if j < 0:
        raise PageFragmentMissing(f"Page.html에 '{end}' 표식이 없습니다 — 조각 표식이 깨졌습니다.")
    if text.find(start, i + len(start), j) >= 0:
        raise PageFragmentMissing(f"Page.html의 '{start}' 표식이 겹쳐 있습니다.")
    body = text[i + len(start):j]
    if not body.strip():
        raise PageFragmentMissing(f"Page.html의 '{name}' 조각이 비어 있습니다.")
    return body


def page_fragments(text: str | None = None) -> PageFragments:
    """Page.html(또는 주어진 글)에서 root·info-css·info-js 조각을 잘라 온다. 표식이 없으면 PageFragmentMissing."""
    if text is None:
        try:
            text = PAGE_HTML.read_text(encoding="utf-8")
        except OSError as e:
            raise PageFragmentMissing("Page.html을 읽을 수 없습니다.") from e
    js = _cut(text, "info-js")
    if "applyInfoState" not in js:
        raise PageFragmentMissing("Page.html의 info-js 조각에 applyInfoState가 없습니다.")
    return PageFragments(root=_cut(text, "root"), info_css=_cut(text, "info-css"), js=js)


# ---- 작은 도구 -----------------------------------------------------------------------

def esc(s: Any) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def safe_url(url: Any) -> str:
    """https 주소만(5단계 링크 규칙). 따옴표·공백·역슬래시·제어 문자가 섞이면 버린다.
    소문자 'https://'만 받는다 — event_page.check_url·웹 앱(Code.gs)·Page.html과 같은 판정."""
    u = str(url or "").strip()
    if not u.startswith("https://") or len(u) <= len("https://") or re.search(r"[\s\"'<>\\\x00-\x1f\x7f]", u):
        return ""
    return u


def _parse_dt(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=KST)
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=KST)


def _date_ko(d: date) -> str:
    return f"{d.year}. {d.month}. {d.day}.({WEEKDAYS_KO[d.weekday()]})"


def dt_text(v: Any) -> str:
    d = _parse_dt(v)
    if d is None:
        return ""
    d = d.astimezone(KST)
    return f"{_date_ko(d.date())} {d:%H:%M}"


def window_text(window: dict | None) -> str:
    """신청 기간 한 줄. 둘 다 모르면 ''(그 줄을 뺀다, 2-1)."""
    w = window or {}
    a, b = dt_text(w.get("from")), dt_text(w.get("to"))
    if a and b:
        return f"{a} ~ {b}"
    if b:
        return f"{b}까지"
    if a:
        return f"{a}부터"
    return ""


def _json_script(obj: Any) -> str:
    """<script> 안에 넣을 JSON. `</`·`<!--`·U+2028/2029를 이스케이프한다."""
    s = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)
    return (s.replace("</", "<\\/").replace("<!--", "<\\!--")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def visible_until(event: Event, inputs: EventPageInputs | None) -> datetime:
    """E3: 입력 visible_until, 없으면 종료(ends_at, 없으면 starts_at) + 30일."""
    if inputs is not None and inputs.visible_until is not None:
        return (_parse_dt(inputs.visible_until) or inputs.visible_until).astimezone(KST)
    return ((event.ends_at or event.starts_at) + VISIBLE_AFTER_END).astimezone(KST)


def info_of(built: dict) -> dict:
    """build_info 결과 {"facts","i1","i2"} → 화면 I(i1 + i2). 부록 A-2 '전체 화면'과 같은 합침."""
    i = dict(built.get("i1") or {})
    i.update(built.get("i2") or {})
    return i


# ---- 상태 판정용 값(I) ------------------------------------------------------------------

def state_values(built: dict, *, visible: datetime | str | None = None, ended: bool = False,
                 apply_state: str | None = None) -> dict:
    """부트스트랩 JSON — 상태 판정에 필요한 값만(5-1 ctx 내용). apply_state·now가 null이면 JS가 apply·기기 시각으로 셈한다.
    ended: 안내만 화면(닫음 또는 열림 기간 지남). apply_state: 로컬이 아는 신청 상태(미리보기만, A-2)."""
    i1 = built.get("i1") or {}
    ap = i1.get("apply") or {}
    vu = visible if visible is not None else built.get("visible_until")
    return {
        "v": i1.get("v", 1),
        "kind_label": i1.get("kind_label", ""),
        "starts_at": i1.get("starts_at"),
        "ends_at": i1.get("ends_at"),
        "event_status": i1.get("event_status", "정상"),
        "status_note": i1.get("status_note", ""),
        "apply": {
            "mode": ap.get("mode", "none"),
            "url": safe_url(ap.get("url")),
            "window": ap.get("window") or {"from": None, "to": None},
            "status": ap.get("status", ""),
            "capacity": ap.get("capacity"),
            "on_full": ap.get("on_full", "close"),
            "text": ap.get("text", ""),
        },
        "visible_until": vu.isoformat() if isinstance(vu, datetime) else vu,
        "ended": bool(ended),
        "apply_state": apply_state,
        "now": None,
    }


# ---- 정적 마크업(2-1 구간 순서) ------------------------------------------------------------

def _cta_a(ap: dict, *, id_: str | None = None, label: str = "신청하기", always: bool = False) -> str:
    """신청 링크 <a class="ip-cta">. 이 앱 모집은 같은 창(_top), 외부 신청 주소는 새 창(5-4).
    주소가 없으면 href 없는 꺼진 단추(JS가 고르기 전 자리). always=False면 그때 숨긴다."""
    url = safe_url(ap.get("url"))
    mode = ap.get("mode", "none")
    ida = f' id="{id_}"' if id_ else ""
    if not url or mode not in ("webapp", "external"):
        hid = "" if always else " hidden"
        return f'<a{ida} class="ip-cta ip-off" aria-disabled="true"{hid}>{esc(label)}</a>'
    tgt = ' target="_blank" rel="noopener noreferrer"' if mode == "external" else ' target="_top"'
    return f'<a{ida} class="ip-cta" href="{esc(url)}"{tgt}>{esc(label)}</a>'


def _has_link(ap: dict) -> bool:
    return ap.get("mode", "none") in ("webapp", "external") and bool(safe_url(ap.get("url")))


def _out(name: str, url: Any) -> str:
    """바깥 링크(새 창). https가 아니면 ''(Page.html infoOut과 같은 규칙)."""
    u = safe_url(url)
    if not u or not (name or "").strip():
        return ""
    return f'<a class="ip-link" href="{esc(u)}" target="_blank" rel="noopener noreferrer">{esc(name)}</a>'


def _row(k: str, v_html: str, *, attrs: str = "") -> str:
    if not v_html:
        return ""
    return f'<div class="ip-row"{attrs}><div class="ip-k">{esc(k)}</div><div class="ip-v">{v_html}</div></div>'


def _sec(title: str, rows: list[str], *, attrs: str = "") -> str:
    real = [r for r in rows if r]
    if not real:
        return ""
    return f'<section class="ip-sec"{attrs}><h2>{esc(title)}</h2>{"".join(real)}</section>'


_RO_TAIL = re.compile(r"[\s)\]}>.,;:'\"·”’]+$")


def josa_ro(text: str) -> str:
    """문의처 뒤 조사 '로'/'으로' — Page.html infoRo와 같은 규칙(시험이 대조). 끝 글자에 받침이 없거나 ㄹ받침이면 '로',
    다른 받침이면 '으로'. 숫자·로마자는 읽는 소리(0 영·3 삼·6 육, m 엠·n 엔, net 넷은 '으로'). 못 고르면 '(으)로'."""
    s = _RO_TAIL.sub("", str(text or ""))
    if not s:
        return "(으)로"
    if s.lower().endswith("net"):
        return "으로"
    c = s[-1]
    if "가" <= c <= "힣":
        return "로" if (ord(c) - 0xAC00) % 28 in (0, 8) else "으로"
    if "0" <= c <= "9":
        return "으로" if c in "036" else "로"
    if c.isascii() and c.isalpha():
        return "으로" if c.lower() in "mn" else "로"
    return "(으)로"


def ended_text(i: dict, now: datetime | None = None) -> str:
    """안내만 화면 한 줄 — Page.html infoEndedText와 같은 말(마침표 없이). 취소·연기는 그 상태, 정상은 행사가 끝난 뒤만
    '종료'(종료 시각, 없으면 시작 시각), 끝나기 전에 닫았으면 '잠시 닫음'. HTML 판은 방문자 기기 시각으로 JS가 다시 고른다."""
    es = i.get("event_status") or "정상"
    if es == "취소":
        return CANCELED_TEXT
    if es == "연기":
        return POSTPONED_TEXT
    raw = i.get("ends_at") or i.get("starts_at")
    try:
        end = datetime.fromisoformat(raw) if isinstance(raw, str) else raw
    except ValueError:
        end = None
    if isinstance(end, datetime):
        if end.tzinfo is None:
            end = end.replace(tzinfo=KST)
        t = now or datetime.now(timezone.utc)
        if t.tzinfo is None:
            t = t.replace(tzinfo=KST)
        if t > end:
            return ENDED_TEXT
    return PAUSED_TEXT


def _check_band(facts: dict) -> str:
    dept = facts.get("dept") or facts.get("organizer") or ""
    contact = (facts.get("contact") or dept).strip()
    text = CHECK_TEXT.format(dept=dept, title=facts.get("title") or "", contact=contact, ro=josa_ro(contact))
    text = re.sub(r"\s+", " ", text)
    return f'<p class="ip-check">{esc(text)}</p>'


def _hero(facts: dict, i: dict, *, banner_name: str | None) -> str:
    ap = i.get("apply") or {}
    parts = ['<header class="ip-hero">']
    if banner_name:
        parts.append(f'<img class="ip-hero-img" src="{esc(banner_name)}" alt="" width="1200" height="630">')
    if i.get("kind_label"):
        parts.append(f'<span class="ip-tag">{esc(i["kind_label"])}</span>')
    parts.append(f'<h1>{esc(facts.get("title"))}</h1>')
    if (i.get("headline") or "").strip():
        parts.append(f'<p class="ip-headline">{esc(i["headline"].strip())}</p>')
    if facts.get("when"):
        parts.append(f'<p class="ip-hero-line info-when" id="info-when">{esc(facts["when"])}</p>')
    if facts.get("venue"):
        parts.append(f'<p class="ip-hero-line">{esc(facts["venue"])}</p>')
    parts.append('<span class="ip-badge" id="info-badge" hidden></span>')
    parts.append(_cta_a(ap, id_="info-cta-hero"))
    parts.append("</header>")
    return "".join(parts)


def _notices(i: dict) -> str:
    rows = []
    for n in [n for n in (i.get("notices") or []) if (n.get("text") or "").strip()][:5]:
        d = str(n.get("date") or "")
        try:
            dd = date.fromisoformat(d)
            shown = f"{dd.year}. {dd.month}. {dd.day}."
        except ValueError:
            shown = d
        rows.append(f'<div class="ip-notice" data-date="{esc(d)}"><time datetime="{esc(d)}">{esc(shown)}</time>'
                    f'<span class="ip-new" hidden>새</span><span>{esc(n.get("text"))}</span></div>')
    return _sec("알림", rows)


def _window_row(i: dict, win: str) -> str:
    """신청 기간 줄(id=info-window). 연기면 '신청: 일정이 정해지면 다시 안내합니다', 취소면 숨김 —
    Page.html infoState.window_line과 같은 결과를 JS 없이도 미리 그린다."""
    if not win:
        return ""
    es = i.get("event_status") or "정상"
    if es == "연기":
        return _row("신청", esc(WINDOW_POSTPONED), attrs=' id="info-window"')
    return _row("신청 기간", esc(win), attrs=' id="info-window"' + (" hidden" if es == "취소" else ""))


# 문의처 글의 전화번호 모양(0으로 시작, 숫자·하이픈)·이메일만 링크로(Page.html infoContactParts와 같은 규칙)
_CONTACT_RE = re.compile(r"0[0-9]{1,2}-[0-9]{3,4}-[0-9]{4}|[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
WINDOW_POSTPONED = "일정이 정해지면 다시 안내합니다"


def contact_parts(text: str | None) -> list[tuple[str, str | None]]:
    """문의처 글 → [(글, 링크 또는 None)]. 전화번호는 tel:, 이메일은 mailto:. 앞뒤에 숫자·하이픈이 붙으면 전화번호가 아니다."""
    s = str(text or "")
    out: list[tuple[str, str | None]] = []
    last = 0
    for m in _CONTACT_RE.finditer(s):
        hit, at = m.group(0), m.start()
        mail = "@" in hit
        if not mail and ((at > 0 and s[at - 1] in "0123456789-") or (m.end() < len(s) and s[m.end()] in "0123456789-")):
            continue
        if at > last:
            out.append((s[last:at], None))
        out.append((hit, ("mailto:" if mail else "tel:") + hit))
        last = m.end()
    if last < len(s):
        out.append((s[last:], None))
    return out


def _contact_html(text: str | None) -> str:
    return "".join(f'<a class="ip-tel" href="{esc(h)}">{esc(t)}</a>' if h else esc(t) for t, h in contact_parts(text))


def _info(facts: dict, i: dict, *, ics_name: str | None) -> str:
    ap = i.get("apply") or {}
    cal = (f'<div class="ip-cal" id="info-cal"><a href="{esc(ics_name)}" download>캘린더에 추가</a></div>'
           if ics_name else "")
    when = f'<div class="info-when">{esc(facts.get("when"))}</div>{cal}'
    win = window_text(ap.get("window")) if ap.get("mode") == "webapp" else ""
    line = (ap.get("text") or "").strip()
    show_line = ap.get("mode", "none") == "none" and bool(line)
    apply_line = (f'<div class="ip-row" id="info-apply-line"{"" if show_line else " hidden"}>'
                  f'<div class="ip-k">신청 방법</div><div class="ip-v">{esc(line) or " "}</div></div>')
    aud = i.get("audience") or {}
    cap = aud.get("capacity")
    bits = [esc(aud.get("text", "").strip())] if (aud.get("text") or "").strip() else []
    if cap:
        bits.append(f"정원 {int(cap)}명")
    aud_html = " · ".join(bits)
    if cap and ((i.get("apply") or {}).get("mode") == "webapp"):
        aud_html += f'<div class="ip-sub">{esc(CAPACITY_NOTE)}</div>'      # 7-4: 모집 정원 도달을 알 수 없다
    return _sec("행사 정보", [
        _row("일시", when), _window_row(i, win), apply_line,
        _row("비용", esc((i.get("fee") or "").strip() or "무료")),
        _row("대상·정원", aud_html), _row("장소", esc(facts.get("venue"))),
    ])


def _intro(i: dict) -> str:
    return _sec("행사 소개", [f"<p>{esc(p.strip())}</p>" for p in (i.get("intro") or []) if p and p.strip()])


def _program(i: dict) -> str:
    cards = []
    for r in i.get("program") or []:
        t = (r.get("start") or "") + (f" – {r['end']}" if r.get("end") else "") + \
            (f"  {r['section']}" if r.get("section") and r.get("section") != r.get("title") else "")
        sub = " · ".join(str(x).strip() for x in (r.get("affiliation"), r.get("topic")) if x and str(x).strip())
        cards.append(f'<div class="ip-card"><div class="ip-time">{esc(t)}</div><div>{esc(r.get("title"))}</div>'
                     + (f'<div class="ip-sub">{esc(sub)}</div>' if sub else "")
                     + (f'<div class="ip-sub">{esc(r["owner"])}</div>' if (r.get("owner") or "").strip() else "")
                     + "</div>")
    return _sec("일정", cards)


def _talks(i: dict) -> str:
    cards = []
    for r in i.get("talks") or []:
        cards.append(f'<div class="ip-card"><div>{esc(r.get("topic") or "")}</div>'
                     + (f'<div class="ip-sub">{esc(r["affiliation"])}</div>' if (r.get("affiliation") or "").strip() else "")
                     + (f'<div class="ip-sub">{esc(r["owner"])}</div>' if (r.get("owner") or "").strip() else "")
                     + "</div>")
    return _sec("발표", cards)


def _directions(facts: dict, i: dict) -> str:
    d = i.get("directions") or {}
    links = [x for x in (_out(k.get("name") or "", k.get("url")) for k in (d.get("links") or [])[:5]) if x]
    return _sec("찾아오는 길", [
        _row("장소", esc(facts.get("venue"))), _row("주소", esc((d.get("address") or "").strip())),
        _row("지도", _out("지도 보기", d.get("map_url"))),
        _row("주차", esc((d.get("parking") or "").strip())), _row("대중교통", esc((d.get("transit") or "").strip())),
        _row("도착", esc((d.get("arrive_by") or "").strip())), _row("준비물", esc((d.get("bring") or "").strip())),
        _row("링크", f'<div class="ip-cal">{"".join(links)}</div>' if links else ""),
        _row("기타", esc((d.get("etc") or "").strip())),
    ])


def _mid(i: dict) -> str:
    ap = i.get("apply") or {}
    hid = "" if _has_link(ap) else " hidden"
    return (f'<section class="ip-sec ip-mid" id="info-cta-mid"{hid}><p>지금 신청하세요</p>'
            f'{_cta_a(ap, always=True)}</section>')


def _contact(facts: dict) -> str:
    return _sec("문의", [_row("주관", esc(facts.get("dept") or facts.get("organizer"))),
                         _row("문의", _contact_html(facts.get("contact")))])


def _foot(i: dict) -> str:
    co = [c.strip() for c in (i.get("co_hosts") or []) if c and c.strip()]
    return ('<footer class="ip-foot">' + (f"<p>공동주관: {esc(', '.join(co))}</p>" if co else "")
            + f"<p>{esc(MADE_BY)}</p></footer>")


def _bar(i: dict) -> str:
    ap = i.get("apply") or {}
    hid = "" if _has_link(ap) else " hidden"
    return (f'<div class="ip-bar" id="info-cta-bar"{hid}><span class="ip-bar-badge"></span>'
            f'{_cta_a(ap, always=True)}</div>')


def _ended(facts: dict, i: dict, *, shown: bool = False, now: datetime | None = None) -> str:
    msg = ended_text(i, now)
    c = (facts.get("contact") or "").strip()
    hid = "" if shown else " hidden"
    return (f'<div class="ip ip-ended" id="info-ended"{hid}>{_check_band(facts)}<h1>{esc(facts.get("title"))}</h1>'
            f'<p id="info-ended-msg">{esc(msg)}.</p>' + (f'<p class="ip-sub">문의: {_contact_html(c)}</p>' if c else "") + "</div>")


def body_html(built: dict, *, banner_name: str | None = None, ics_name: str | None = ICS_NAME,
              ended: bool = False, now: datetime | None = None) -> str:
    """미리 그린 본문(2-1 순서 0~10 + 신청 막대 + 안내만 화면). Page.html renderInfo()와 같은 id·class·구간 순서다.
    모든 글은 이스케이프한다. JS가 없으면 이 모양 그대로 보인다(본문·신청 링크).
    ended면 전체 화면(info-full)을 빼고 안내만 화면(info-ended)을 보인다 — JS가 꺼져 있어도 안내만(6-2)."""
    facts = built.get("facts") or {}
    i = info_of(built)
    if ended:
        return f'<main class="ip-main">{_ended(facts, i, shown=True, now=now)}</main>'
    full = "".join([
        _check_band(facts), '<p class="ip-banner" id="info-banner" hidden></p>',
        _hero(facts, i, banner_name=banner_name), _notices(i), _info(facts, i, ics_name=ics_name), _intro(i),
        _program(i), _talks(i), _directions(facts, i), _mid(i), _contact(facts), _foot(i), _bar(i),
    ])
    return f'<main class="ip-main"><div class="ip" id="info-full">{full}</div>{_ended(facts, i, now=now)}</main>'


# 상태 고르기는 공유 조각(applyInfoState) 한 곳. 여기서는 '새' 표시(최근 7일 알림)만 방문자 기기 시각으로 켠다
_BOOT = """(function(){var I=%(I)s;var now=%(now)s;
try{applyInfoState(document,I,now);}catch(e){}
try{var KST=32400000,today=Math.floor((now+KST)/86400000),n=document.querySelectorAll('.ip-notice[data-date]');
for(var j=0;j<n.length;j++){var d=Math.floor((Date.parse(n[j].getAttribute('data-date')+'T00:00:00+09:00')+KST)/86400000);
if(today-d>=0&&today-d<%(new_days)d){var b=n[j].querySelector('.ip-new');if(b)b.hidden=false;}}}catch(e){}
})();"""


def render_html(info_ctx: dict, *, page_css: str, page_js: str, banner_name: str | None = None,
                base_url: str = "", marker: str = "", noindex: bool = True, view: View = "desktop",
                now: datetime | None = None, preview_note: str = "", ics_name: str | None = ICS_NAME,
                visible: datetime | str | None = None, ended: bool = False,
                apply_state: str | None = None) -> str:
    """정적 마크업 + 공유 조각 HTML 한 장(부록 A-4).

    info_ctx: event_page.build_info 결과 {"facts","i1","i2"}(+선택 "visible_until").
    now: 주면 그 시각으로 상태를 고른다(미리보기). 없으면 방문자 기기 시각(Date.now(), HTML 판).
    banner_name: 같은 폴더의 배너 파일 이름. base_url이 있으면 og:image = {base}/{banner_name}(절대 주소, 7-1)."""
    if view not in VIEW_CSS:
        raise ValueError("view는 desktop 또는 mobile입니다")
    facts = info_ctx.get("facts") or {}
    i = info_of(info_ctx)
    title = (facts.get("title") or "").strip()
    # 연기·취소면 옛 일시 대신 상태 문구(카톡 미리보기에 옛 날짜가 나가지 않게, promo.web_banner.STATUS_LINE과 같은 말)
    when = OG_STATUS_WHEN.get(i.get("event_status") or "정상") or (facts.get("when") or "").strip()
    desc_bits = [(i.get("headline") or "").strip(), when, (facts.get("venue") or "").strip()]
    desc = " · ".join(b for b in desc_bits if b)
    head = ['<meta charset="utf-8">', '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f'<meta http-equiv="Content-Security-Policy" content="{esc(EXPORT_CSP)}">',
            f"<title>{esc(title)}</title>", f'<meta name="description" content="{esc(desc)}">']
    if noindex:
        head.append('<meta name="robots" content="noindex">')
    if marker:
        head.append(f'<meta name="ueh-event" content="{esc(marker)}">')
    head += [f'<meta property="og:title" content="{esc(title)}">',
             f'<meta property="og:description" content="{esc(desc)}">',
             '<meta property="og:type" content="website">']
    base = safe_url(base_url).rstrip("/")
    if base:
        head.append(f'<meta property="og:url" content="{esc(base + "/")}">')
        if banner_name:
            head.append(f'<meta property="og:image" content="{esc(base + "/" + banner_name)}">')
            head += ['<meta property="og:image:width" content="1200">',
                     '<meta property="og:image:height" content="630">']
    css = BASE_CSS + "\n" + page_css + "\n" + VIEW_CSS[view]
    head.append(f"<style>{css}</style>")
    vis = visible if visible is not None else info_ctx.get("visible_until")
    boot = _BOOT % {"I": _json_script(state_values(info_ctx, visible=vis, ended=ended, apply_state=apply_state)),
                    "now": str(int(now.timestamp() * 1000)) if now is not None else "Date.now()",
                    "new_days": NEW_NOTICE_DAYS}
    note = f'<p class="ip-preview-note">{esc(preview_note)}</p>' if preview_note else ""
    script_js = page_js.replace("</script", "<\\/script")
    return ("<!doctype html>\n<html lang=\"ko\"><head>" + "".join(head) + "</head>"
            f'<body class="ip" data-view="{view}">' + note
            + body_html(info_ctx, banner_name=banner_name, ics_name=ics_name, ended=ended, now=now)
            + f"<script>{script_js}\n{boot}</script></body></html>\n")


# ---- .ics ---------------------------------------------------------------------------

def _ics_text(s: str) -> str:
    return (s or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n") \
        .replace("\n", "\\n").replace("\r", "\\n")


def _fold(line: str) -> list[str]:
    """RFC 5545 3.1: 75옥텟마다 접는다(UTF-8 글자를 쪼개지 않는다). 이어지는 줄은 공백 하나로 시작."""
    out: list[str] = []
    cur, size, limit = "", 0, 75
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > limit:
            out.append(cur)
            cur, size, limit = " ", 1, 75
        cur += ch
        size += n
    out.append(cur)
    return out


def _utc(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def build_ics(*, title: str, starts_at: datetime | str, ends_at: datetime | str | None, location: str = "",
              url: str = "", uid: str, now: datetime, contact: str = "") -> str:
    """VEVENT 하나(Asia/Seoul → UTC). 종료가 없으면 시작과 같다(2-2 종료 규칙). CRLF·줄 접기.
    장소는 '장소, 주소'(부르는 쪽이 붙임), 설명은 '문의: …'와 '행사 안내: 주소' — 웹 앱판 .ics와 같은 내용(5-4)."""
    s = _parse_dt(starts_at)
    if s is None:
        raise ValueError("시작 시각이 없습니다")
    e = _parse_dt(ends_at) or s
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//UOU Event Helper//event_page//KO", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", "BEGIN:VEVENT", f"UID:{_ics_text(uid)}", f"DTSTAMP:{_utc(now)}",
             f"DTSTART:{_utc(s)}", f"DTEND:{_utc(e)}", f"SUMMARY:{_ics_text(title)}"]
    if location.strip():
        lines.append(f"LOCATION:{_ics_text(location.strip())}")
    u = safe_url(url)
    desc = ([f"문의: {contact.strip()}"] if contact.strip() else []) + ([f"행사 안내: {u}"] if u else [])
    if desc:
        lines.append(f"DESCRIPTION:{_ics_text(chr(10).join(desc))}")
    if u:
        lines.append(f"URL:{u}")
    lines += ["END:VEVENT", "END:VCALENDAR"]
    return "".join(part + "\r\n" for line in lines for part in _fold(line))


# ---- README -------------------------------------------------------------------------

def readme_text(*, title: str, banner_name: str | None, has_ics: bool, base_url: str) -> str:
    lines = [
        f"{title} — 행사 소개 페이지(HTML 판)",
        "",
        "이 폴더의 파일",
        f"- {INDEX_NAME}: 소개 화면. 외부 자원을 쓰지 않습니다.",
    ]
    if banner_name:
        lines.append(f"- {banner_name}: 대표 이미지(1200×630). 카톡 미리보기와 첫 화면에 씁니다.")
    if has_ics:
        lines.append(f"- {ICS_NAME}: [캘린더에 추가]용 일정 파일.")
    lines += [
        "",
        "올리는 법",
        "1. 이 폴더의 파일을 모두 같은 곳에 그대로 올립니다(파일 이름을 바꾸지 마세요).",
        f"   {INDEX_NAME}을 파일 그대로 올려 그 주소로 열리는 곳이어야 합니다(부서 서버, 정적 호스팅 등).",
        "2. 올린 주소를 행사도우미 [행사 소개 페이지]의 [올리기] 탭 > 올린 주소 칸에 넣고 다시 내보낸 뒤 다시 올립니다.",
        "   그래야 카톡 미리보기에 배너가 뜹니다(og:image는 절대 주소여야 합니다).",
        "3. [확인]을 누르면 행사도우미가 그 주소를 한 번 열어 이 행사의 페이지가 맞는지 봅니다.",
        "",
        "게시판에 올리면",
        "- 학교·부서 게시판 글은 본문만 붙습니다. 머리(<head>)와 스크립트가 빠지므로 카톡 미리보기·주소 확인·",
        "  모집 상태 표시가 되지 않습니다. 미리 그린 본문과 신청 링크는 보입니다.",
        "",
        "다시 내보냈을 때(일시·장소가 바뀐 경우 등)",
        "- 다시 올린 뒤 카카오 공유 디버거(developers.kakao.com 도구 > 공유 디버거)에 주소를 넣고 [캐시 초기화]를 누르세요.",
        "- 이미 대화방에 공유된 미리보기는 바뀌지 않을 수 있으니 알림으로 다시 알리세요.",
        "",
        "알아 둘 것",
        "- 이 파일은 정적이라 모집을 일찍 닫거나 정원이 차도 저절로 바뀌지 않습니다. 신청 버튼을 누르면 모집 페이지가",
        "  실제 상태를 보여 줍니다. 모집을 일찍 닫았으면 다시 내보내 올려 주세요.",
        "- 행사도우미는 올린 곳의 파일을 내리거나 지울 수 없습니다. 기간이 끝나면 올린 곳에서 직접 내려 주세요.",
    ]
    if not base_url:
        lines += ["", f"- {OG_IMAGE_HINT}."]
    return "\r\n".join(lines) + "\r\n"


# ---- 해시(바뀜 판정, 9장 HTML 판) ------------------------------------------------------------

def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def content_parts(built: dict, inputs: EventPageInputs, *, visible: datetime | None = None) -> dict[str, str]:
    """HTML 판 내용 해시 조각(9장 표 HTML 판 열 — 모집 창·상태 포함). event_page의 바뀜 판정이 같은 함수를 쓴다."""
    vu = visible or _parse_dt(built.get("visible_until")) or _parse_dt(inputs.visible_until)
    if vu is None:
        i1 = built.get("i1") or {}
        end = _parse_dt(i1.get("ends_at")) or _parse_dt(i1.get("starts_at"))
        vu = end + VISIBLE_AFTER_END if end is not None else None
    if isinstance(vu, datetime):
        vu = vu.astimezone(KST)
    return {
        "facts": _sha(built.get("facts") or {}),
        "i1": _sha(built.get("i1") or {}),
        "i2": _sha(built.get("i2") or {}),
        "head": _sha({"base_url": inputs.export_base_url, "noindex": inputs.noindex,
                      "visible_until": vu.isoformat() if isinstance(vu, datetime) else vu,
                      "closed": inputs.status == "closed"}),        # 닫으면 HTML 판은 안내만 화면 — 바뀜으로 잡는다
    }


def content_hash(parts: dict[str, str]) -> str:
    return _sha(parts)


# ---- 입력·meta(같은 파일을 event_page와 같은 방식으로 읽고 쓴다) ------------------------------------

def _module_dir(folder: Path) -> Path:
    return Path(folder) / "outputs" / MODULE


def read_inputs(folder: Path) -> EventPageInputs:
    from app.attendee import pages
    inp = pages.read_inputs(Path(folder), MODULE)
    assert isinstance(inp, EventPageInputs)
    return inp


def write_inputs(folder: Path, inputs: EventPageInputs) -> None:
    try:
        from app.attendee import event_page as ep
        fn = getattr(ep, "write_inputs", None)
    except ImportError:
        fn = None
    if fn is not None:
        fn(Path(folder), inputs)
        return
    from app.attendee import pages
    pages.write_inputs(Path(folder), MODULE, inputs)


def read_meta(folder: Path) -> EventPageMeta:
    try:
        return EventPageMeta.model_validate_json((_module_dir(folder) / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, ValidationError):
        return EventPageMeta()


def write_meta(folder: Path, meta: EventPageMeta) -> None:
    atomic_write_text(_module_dir(folder) / "meta.json", meta.model_dump_json(indent=2) + "\n")


def ensure_marker(folder: Path, inputs: EventPageInputs, event_id: str | None = None) -> EventPageInputs:
    """export_marker가 없으면 무작위로 만들어 입력에 적는다(7-2 — page_id가 아님).
    event_id를 주면 소개 페이지 잠금 안에서 입력을 다시 읽고 쓴다(그 사이 저장한 값을 덮지 않게)."""
    if inputs.export_marker:
        return inputs
    if event_id is None:
        inputs = inputs.model_copy(update={"export_marker": secrets.token_urlsafe(MARKER_BYTES)})
        write_inputs(folder, inputs)
        return inputs
    from app.attendee import event_page as ep
    with ep.lock(event_id):
        cur = read_inputs(folder)
        if not cur.export_marker:
            cur = cur.model_copy(update={"export_marker": secrets.token_urlsafe(MARKER_BYTES)})
            write_inputs(folder, cur)
    return cur


def _build(event: Event, folder: Path, inputs: EventPageInputs, settings: Any, now: datetime) -> dict:
    from app.attendee import event_page as ep
    return ep.build_info(event, Path(folder), inputs, settings, now=now)


# ---- 관문(올리기·내보내기 때 4-2 검사) ---------------------------------------------------------

def gate_findings(event: Event, folder: Path, inputs: EventPageInputs, built: dict) -> list[Finding]:
    """내보내기를 막는 오류: 한 줄 요약·소개글·식순 이름 검사(4-2), 문의처 형태(3장 — 주의를 오류로)."""
    from app.attendee import event_page_intro as intro
    from app.checks import promo as pchecks
    names, _ = intro.name_dictionary(event, folder)
    out: list[Finding] = []
    out += [f.model_copy(update={"message": "한 줄 요약: " + f.message})
            for f in intro.check(event, folder, inputs.headline, kind="headline", names=names)]
    paras = (built.get("i2") or {}).get("intro") or []
    if paras:
        out += [f.model_copy(update={"message": "소개글: " + f.message})
                for f in intro.check(event, folder, "\n".join(paras), kind="intro", names=names)]
    show = bool(inputs.show_speaker_names and inputs.speaker_consent_at)
    out += intro.program_findings(event, folder, names=names, show_names=show)
    out += intro.free_text_findings(event, folder, inputs, names=names, show_names=show)   # 공개 자유 글 칸(event_page와 같다)
    contact = ((built.get("facts") or {}).get("contact") or "")
    out += [f.model_copy(update={"level": "오류"}) for f in pchecks.contact_findings(contact)]
    return out


def _leaks_secret(text: str, inputs: EventPageInputs) -> bool:
    """소개 page_id·소개 공개 토큰(옛 토큰 포함)이 글에 있는가(7-1 '넣지 않는 것'). 관리 열쇠는 이 경로가 읽지도
    않으므로(키체인을 열지 않는다) 따로 보지 않는다 — 시험이 열쇠 모양 값이 없음을 본다."""
    vals = [inputs.page_id, inputs.tokens.get("info", "")] + [p.token for p in inputs.prev_tokens if p.kind == "info"]
    return any(v and len(v) >= 8 and v in text for v in vals)


# ---- 내보내기 -----------------------------------------------------------------------

@dataclass
class ExportResult:
    dir: Path
    zip: Path
    files: list[str]
    banner: str | None
    sha256: str
    marker: str
    meta: EventPageMeta
    warnings: list[str] = field(default_factory=list)


def folder_name(event: Event) -> str:
    return f"{FOLDER_PREFIX}{event.starts_at.astimezone(KST).date().isoformat()}"


def export(event: Event, folder: Path, settings: Any, *, now: datetime | None = None,
           banner_renderer=None, fragments: PageFragments | None = None) -> ExportResult:
    """HTML 판 폴더·zip을 만들고 meta에 적는다(7-1). 관문 오류면 ExportError. 부르는 쪽은 소개 페이지 잠금을 쥐지
    않는다 — 입력(표식)·meta 쓰기는 이 안에서 ep.lock을 쥐고 다시 읽어 쓴다(올리기와 겹쳐도 덮지 않게).

    banner_renderer: (event, folder) → (png, jpg). 비우면 promo.web_banner.render. 시험이 가짜를 넣는 자리."""
    now = now or now_kst()
    folder = Path(folder)
    frags = fragments or page_fragments()
    inputs = read_inputs(folder)
    built = _build(event, folder, inputs, settings, now)
    findings = gate_findings(event, folder, inputs, built)
    if any(f.level == "오류" for f in findings):
        raise ExportError("검사에 걸린 줄이 있어 내보내지 않았습니다.", [f for f in findings if f.level == "오류"])
    inputs = ensure_marker(folder, inputs, event.id)
    vis = visible_until(event, inputs)
    ended = inputs.status == "closed"            # 닫은 페이지는 안내만 화면(정원·모집 상태는 모른다, 7-4)
    warnings: list[str] = []
    # 배너(실패해도 본문은 낸다 — 미리보기 이미지만 빠진다)
    banner_name: str | None = None
    jpg = b""
    try:
        if banner_renderer is None:
            from app.promo import web_banner
            from app.contracts import Settings
            st = settings if isinstance(settings, Settings) else None
            banner_renderer = lambda ev, fd: web_banner.render(ev, fd, settings=st)  # noqa: E731
        _png, jpg = banner_renderer(event, folder)
        banner_name = f"banner-{hashlib.sha256(jpg).hexdigest()[:8]}.jpg"
    except Exception as e:   # noqa: BLE001 — 브라우저·글꼴 없음 등. 화면에 알린다
        warnings.append(f"웹 배너를 만들지 못해 대표 이미지 없이 내보냈습니다: {e}")
    i1 = built.get("i1") or {}
    has_ics = (i1.get("event_status") or "정상") == "정상" and bool(i1.get("starts_at") or event.starts_at)
    page = render_html(built, page_css=frags.css, page_js=frags.js, banner_name=banner_name,
                       base_url=inputs.export_base_url, marker=inputs.export_marker, noindex=inputs.noindex,
                       view="desktop", ics_name=ICS_NAME if has_ics else None, visible=vis, ended=ended)
    if not safe_url(inputs.export_base_url):
        warnings.append(OG_IMAGE_HINT + ".")
    facts = built.get("facts") or {}
    files: dict[str, bytes] = {INDEX_NAME: page.encode("utf-8")}
    if banner_name:
        files[banner_name] = jpg
    if has_ics:
        files[ICS_NAME] = build_ics(title=facts.get("title") or event.title,
                                    starts_at=i1.get("starts_at") or event.starts_at,
                                    ends_at=i1.get("ends_at") or event.ends_at,
                                    location=", ".join(x for x in (
                                        (facts.get("venue") or event.venue.name or "").strip(),
                                        ((info_of(built).get("directions") or {}).get("address") or "").strip()) if x),
                                    url=inputs.export_base_url, uid=f"{inputs.export_marker}@uou-event-helper",
                                    now=now, contact=(facts.get("contact") or "").strip()).encode("utf-8")
    files[README_NAME] = readme_text(title=facts.get("title") or event.title, banner_name=banner_name,
                                     has_ics=has_ics, base_url=safe_url(inputs.export_base_url)).encode("utf-8")
    for name, data in files.items():
        if name != banner_name and _leaks_secret(data.decode("utf-8"), inputs):
            raise ExportError("내보낼 파일에 소개 페이지 주소 값이 섞여 내보내지 않았습니다.", status=500,
                              code="export_secret")
    # 쓰기: 같은 export/ 안 임시 폴더에 다 쓴 뒤 바꿔 넣는다(반쪽 폴더가 남지 않게)
    base = _module_dir(folder) / EXPORT_DIR
    base.mkdir(parents=True, exist_ok=True)
    name = folder_name(event)
    target = base / name
    tmp = Path(tempfile.mkdtemp(prefix=f".{name}.", dir=base))
    try:
        for fname, data in files.items():
            (tmp / fname).write_bytes(data)
        old = None
        if target.exists():
            old = base / f".{name}.old"
            if old.exists():
                shutil.rmtree(old)
            target.rename(old)
        tmp.rename(target)
        if old is not None:
            shutil.rmtree(old, ignore_errors=True)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    zpath = base / f"{name}.zip"
    ztmp = base / f".{name}.zip.tmp"
    with zipfile.ZipFile(ztmp, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for fname in files:
            z.write(target / fname, arcname=f"{name}/{fname}")
    ztmp.replace(zpath)
    parts = content_parts(built, inputs, visible=vis)
    sha = content_hash(parts)
    from app.attendee import event_page as ep
    with ep.lock(event.id):                      # 올리기(publish)가 meta를 쓰는 중이면 기다린 뒤 최신 meta 위에
        meta = read_meta(folder).model_copy(update={
            "exported_at": now, "export_sha256": sha, "export_parts": parts,
            "exported_when": str(facts.get("when") or ""), "exported_where": str(facts.get("venue") or ""),
            "export_dir": name,
        })
        write_meta(folder, meta)
    return ExportResult(dir=target, zip=zpath, files=list(files), banner=banner_name, sha256=sha,
                        marker=inputs.export_marker, meta=meta, warnings=warnings)


# ---- 로컬 미리보기(5-5) ------------------------------------------------------------------

def render_preview(event: Event, folder: Path, settings: Any, *, view: View = "mobile",
                   now: datetime | None = None, fragments: PageFragments | None = None) -> str:
    """실제 틀(Page.html 조각)로 그린 미리보기 HTML. 미리보기 시각으로 상태를 고른다. 배너는 넣지 않는다(웹 앱판은
    글자로 된 첫 화면, E7). 저장하지 않는다."""
    from app.attendee import event_page as ep
    now = now or now_kst()
    frags = fragments or page_fragments()
    inputs = read_inputs(Path(folder))
    built = _build(event, Path(folder), inputs, settings, now)
    # 로컬이 아는 닫힘·신청 상태(정원 포함)로 그린다(5-5·A-2). 모집 연결이 있을 때만 apply_state를 넣는다
    ended = ep.ended(event, inputs, now=now)
    apply_state = None
    if not ended and ((built.get("i1") or {}).get("apply") or {}).get("mode") == "webapp":
        apply_state = ep.local_apply_state(event, Path(folder), now=now)
    return render_html(built, page_css=frags.css, page_js=frags.js, banner_name=None, base_url="",
                       marker="", noindex=True, view=view, now=now, preview_note=PREVIEW_NOTE,
                       ics_name=None, visible=visible_until(event, inputs), ended=ended, apply_state=apply_state)


# ---- 주소 확인(7-2) -------------------------------------------------------------------

_META_RE = re.compile(r"<meta\b[^>]*>", re.I)
_NAME_RE = re.compile(r"""\bname\s*=\s*["']?ueh-event["'\s/>]""", re.I)
_CONTENT_RE = re.compile(r"""\bcontent\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", re.I)


@dataclass
class VerifyResult:
    ok: bool
    reason: str = ""          # 'ok'·'not_https'·'no_marker'·'mismatch'·'http_<code>'·'too_large'·'network'


def page_marker(text: str) -> str | None:
    """글에서 <meta name="ueh-event" content="…"> 값. 없으면 None."""
    for m in _META_RE.finditer(text or ""):
        tag = m.group(0)
        if _NAME_RE.search(tag):
            c = _CONTENT_RE.search(tag)
            if c:
                return html.unescape(next(g for g in c.groups() if g is not None))
    return None


def verify_detail(url: str, marker: str, *, transport=None) -> VerifyResult:
    """https GET 한 번(타임아웃 10초, 1MB 상한) → 표식 비교. 넘겨주기는 https만 3번까지 따른다."""
    import httpx
    u = safe_url(url)
    if not u:
        return VerifyResult(False, "not_https")
    if not marker:
        return VerifyResult(False, "no_marker")
    try:
        with httpx.Client(timeout=VERIFY_TIMEOUT_S, transport=transport, follow_redirects=False,
                          headers={"User-Agent": "uou-event-helper/verify"}) as client:
            for _ in range(4):
                with client.stream("GET", u) as res:
                    if res.status_code in (301, 302, 303, 307, 308):
                        nxt = safe_url(str(res.url.join(res.headers.get("location", ""))))
                        if not nxt:
                            return VerifyResult(False, "not_https")
                        u = nxt
                        continue
                    if res.status_code != 200:
                        return VerifyResult(False, f"http_{res.status_code}")
                    buf = bytearray()
                    for chunk in res.iter_bytes():
                        buf += chunk
                        if len(buf) > VERIFY_MAX_BYTES:
                            return VerifyResult(False, "too_large")
                    found = page_marker(buf.decode("utf-8", errors="replace"))
                    if found is None:
                        return VerifyResult(False, "no_marker")
                    if hmac.compare_digest(found.encode("utf-8"), marker.encode("utf-8")):
                        return VerifyResult(True, "ok")
                    return VerifyResult(False, "mismatch")
            return VerifyResult(False, "network")
    except httpx.HTTPError:
        return VerifyResult(False, "network")


def verify(url: str, marker: str, *, transport=None) -> bool:
    """올린 주소의 행사 표식이 export_marker와 같은가(부록 A-4)."""
    return verify_detail(url, marker, transport=transport).ok
