"""행사 소개 페이지(event_page) — 입력·meta·화면 내용(i1·i2) 짓기·관문·올리기(test → 휴대폰 확인 → open)·닫기·
토큰 교체·포스터 QR 연결·공간 검사·알림 초안·안내 문안 가져오기·바뀜 판정(docs/event-page-design.md 3·4·6·8·9장, 부록 A).

웹 앱 호출은 attendee.webapp.WebappClient, 보내는 본문은 build_body만 짓는다. **명단을 읽지 않는다**(8장) —
private/roster/·private/names.json은 이 모듈이 열지 않는다(이름 검사는 event_page_intro.check가 따로 한다).

지키는 것
- 사실은 코드가 원천(event.json·모집 입력·포스터 입력)에서 끼우고, 사람이 확인한 글(headline·intro)만 싣는다(3장).
  확인하지 않은 소개글은 싣지 않는다 — 소개 구간만 빠지고 올리기는 막지 않는다(2-1 순서 4).
- 이름 공개를 켜지 않았으면 식순·발표의 owner는 ''(E5). 켜려면 speaker_consent_at이 있어야 한다.
- 문의처가 휴대전화·개인 메일 형태면 checks/promo.contact_findings의 '주의'를 '오류'로 올려 올리기를 막는다(3장).
- 기간 숫자(종료 + 30일 = visible_until 기본, + 60일 = purge_by)는 로컬이 계산해 싣는다(6-1 '기간 값은 로컬에').
- 웹 앱판 바뀜은 모집 창·상태를 보지 않는다(웹 앱이 실시간으로 읽음, 6-5). HTML 판 바뀜은 본다(9장).
- meta(outputs/event_page/meta.json)는 해시·시각·바이트 수와 이미 공개된 일시·장소 화면 문자열 사본뿐이다
  (published_when·published_where — 알림 초안용, 9장 '값 없음' 원칙의 예외). 일시 사본은 facts.when(웹 앱·HTML 판이
  같은 값)이고, 올린 i1·i2 바이트 수는 config_parts의 '#i1'·'#i2' 칸에 둔다(계약 모델을 늘리지 않으려고 — 바뀜 판정은
  PARTS 이름만 보므로 섞이지 않는다). HTML 판 해시는 event_page_export.content_parts·content_hash가 원천이다.

다른 갈래(import만): event_page_intro.check/draft(소개글 검사·초안), event_page_export(미리보기·HTML 판).
없으면 그 부분만 건너뛴다. 값(토큰·주소)은 로그·예외 문구에 넣지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Literal, get_args
from urllib.parse import parse_qs, urlsplit

from pydantic import ValidationError

from app.attendee import config as page_config
from app.attendee import tokens
from app.attendee import webapp
from app.contracts import (AttendeePageSettings, BannerStatus, EventPageDirections, EventPageInputs, EventPageLink,
                           EventPageMeta, EventPageNotice, EventPageView, Finding, RecruitPageInputs)
from app.events.schema import Event
from app.events.store import KST, atomic_write_text, now_kst

log = logging.getLogger(__name__)

MODULE = "event_page"
KIND = "info"
ACCESS = "info"
INPUTS_FILE = "inputs.json"
META_FILE = "meta.json"
INFO_VERSION = 1                                # I1·I2의 v(부록 A-1)
VISIBLE_AFTER_END = timedelta(days=30)          # E3: 종료 + 30일까지 전체 화면
PURGE_AFTER_VISIBLE = timedelta(days=60)        # 6-3: 안내만 화면을 두는 기간(12장 질문 4)
FIRST_PUBLISH_MIN_FREE = 15_000                 # 6-3: 첫 올리기는 남은 공간 15KB 미만이면 막음
QUOTA_WARN_RATIO = 0.8                          # 6-3: 기존 80% 주의를 올릴 때도
NOTICE_TEXT_MAX = 120
CO_HOSTS_MAX = 5
# facts 칸 상한(웹 앱 op=config가 보는 것과 같음, Code.gs adminText_)
FACT_LIMITS = {"title": 120, "when": 80, "venue": 80, "dept": 60, "contact": 120}
# 행사 사실(event.json)에서 온 I1·I2 칸의 웹 앱 상한(Code.gs INFO_LIMITS·INFO_MAX) — 넘기지 않게 로컬이 자른다
SRC_LIMITS = {"kind_label": 20, "co_host": 60, "audience": 200, "apply_text": 200, "prog_title": 120,
              "prog_section": 60, "affiliation": 80, "topic": 120, "owner": 40, "url": 300}
INFO_MAX = {"intro": 20, "program": 40, "talks": 40}
# 사람이 화면에서 바꾸지 않는 칸 — PUT inputs가 보낸 값은 버린다. intro 확정은 POST intro/confirm만,
# 이름 공개 동의는 POST speaker-consent만, HTML 판 표식·주소 확인은 내보내기·POST export/verify만
SERVER_FIELDS = ("page_id", "tokens", "prev_tokens", "status", "test_checked_at", "intro", "intro_confirmed_at",
                 "intro_source_hash", "speaker_consent_at", "export_marker", "export_verified_at",
                 "directions_imported_sha", "last_seq", "consent_version", "purge_by")
ROTATE_WARNING = ("인쇄한 포스터·현수막의 QR이 24시간 뒤 열리지 않습니다. 인쇄물을 다시 내야 합니다. "
                  "그래도 소개 페이지 주소를 바꾸려면 한 번 더 확인하세요.")
SPACE_BLOCK = "끝난 행사의 소개 페이지를 닫아 주세요(닫으면 큰 몫이 지워집니다)."
SPACE_WARN = "이 페이지를 올리면 다른 행사의 신청 접수 여유가 줄어듭니다."
# 포스터 QR 단추(화면 이름 그대로) — 알림 문구가 가리키는 곳
POSTER_QR_BUTTON = "[올리기] 탭의 [포스터 QR을 소개 주소로]"
PRINTED_NOTE = ("이미 인쇄·발주한 포스터·현수막이 있어 포스터 QR을 모집 페이지 주소 그대로 두었습니다(그 QR로도 신청은 "
                "됩니다). 소개 주소로 바꾸려면 " + POSTER_QR_BUTTON + "를 누르세요.")
PRINTED_STALE_NOTE = ("이미 인쇄·발주한 포스터·현수막이 있어 포스터 QR을 옛 소개 주소 그대로 두었습니다. 옛 주소는 24시간 뒤 "
                      "열리지 않습니다. " + POSTER_QR_BUTTON + "를 누른 뒤 인쇄물을 다시 내세요.")
EXTERNAL_NOTE = ("포스터 QR에 다른 신청 주소(구글폼 등)가 있어 그대로 두었습니다. 이 주소를 소개 페이지 [신청하기]로 옮기고 "
                 "QR을 소개 주소로 바꾸려면 " + POSTER_QR_BUTTON + "를 누르세요.")
SPEAKER_CONSENT_HINT = "[공개 범위] 탭에서 '발표자 이름을 공개합니다'를 켜고 동의를 확인하세요."
REOPEN_HINT = "다시 열려면 [다시 올리기(시험)] → 휴대폰으로 확인 → [공개]를 하세요."
HTML_TAKE_DOWN = "올린 곳에서 HTML 판을 직접 내리거나 다시 내보내 올려 주세요."
_BANNER_ORDER = get_args(BannerStatus)
_PRINTED_FROM = _BANNER_ORDER.index("의뢰")

Status = Literal["draft", "test", "open", "closed"]
PosterQrResult = Literal["filled", "same", "other", "printed", "external", "none"]


class EventPageError(ValueError):
    """입력·상태 오류(422 invalid 또는 status/code를 정한 것). 메시지에 값은 넣지 않는다."""

    def __init__(self, message: str, *, status: int = 422, code: str = "invalid",
                 findings: list[Finding] | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.findings = findings or []


# 마지막으로 올린 i1·i2 바이트 수를 적는 config_parts 칸(6-3 공간 검사 '늘어날 바이트 = 새 − 기존'). 값이 아니라 크기
BYTES_KEYS = {"i1": "#i1", "i2": "#i2"}


# ---- 경로·읽기·쓰기 ------------------------------------------------------------------

def module_dir(folder: Path) -> Path:
    return Path(folder) / "outputs" / MODULE


def inputs_path(folder: Path) -> Path:
    return module_dir(folder) / INPUTS_FILE


def meta_path(folder: Path) -> Path:
    return module_dir(folder) / META_FILE


def export_root(folder: Path) -> Path:
    """HTML 판 폴더들이 놓이는 곳(outputs/event_page/export/, 7-1)."""
    return module_dir(folder) / "export"


def read_inputs(folder: Path, strict: bool = True) -> EventPageInputs:
    try:
        raw = inputs_path(folder).read_text(encoding="utf-8")
    except FileNotFoundError:
        return EventPageInputs()
    except (OSError, UnicodeDecodeError) as e:
        if strict:
            raise EventPageError("소개 페이지 입력 파일을 읽을 수 없습니다.") from e
        return EventPageInputs()
    try:
        return EventPageInputs.model_validate_json(raw)
    except (ValidationError, ValueError) as e:
        if strict:
            raise EventPageError("소개 페이지 입력 파일이 손상됐습니다. 입력을 다시 저장하세요.") from e
        return EventPageInputs()


def saved(folder: Path) -> bool:
    return inputs_path(folder).is_file()


def file_sha(folder: Path) -> str:
    try:
        return hashlib.sha256(inputs_path(folder).read_bytes()).hexdigest()
    except OSError:
        return ""


def write_inputs(folder: Path, inputs: EventPageInputs) -> str:
    text = inputs.model_dump_json(indent=2) + "\n"
    atomic_write_text(inputs_path(folder), text)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_meta(folder: Path) -> EventPageMeta:
    try:
        return EventPageMeta.model_validate_json(meta_path(folder).read_text(encoding="utf-8"))
    except (OSError, ValueError, ValidationError):
        return EventPageMeta()


def write_meta(folder: Path, meta: EventPageMeta) -> None:
    atomic_write_text(meta_path(folder), meta.model_dump_json(indent=2) + "\n")


def published_bytes(meta: EventPageMeta) -> dict[str, int]:
    out: dict[str, int] = {}
    for k, key in BYTES_KEYS.items():
        try:
            out[k] = int(meta.config_parts.get(key, "") or 0)
        except ValueError:
            out[k] = 0
    return {k: v for k, v in out.items() if v}


def lock(event_id: str):
    from app.docs.store import artifact_lock
    return artifact_lock(event_id, MODULE)


# ---- 주소 검사(4-1 '주소 검사') -----------------------------------------------------------

_URL_BAD = re.compile(r"[\\\x00-\x1f\x7f]")      # 역슬래시·제어 문자


def check_url(url: str, what: str) -> str:
    """빈 값 또는 https:// 절대 주소만. javascript:·data:·http:는 막는다(422). 앞뒤 공백은 지운다.

    웹 앱(Code.gs)·Page.html 규칙(https:// 뒤에 공백·<>"' 없음)과 같게 **소문자** 'https://'로 시작해야 하고,
    공백·<>"'·역슬래시·제어 문자를 받지 않는다(event_page_export.safe_url과 같은 판정)."""
    u = (url or "").strip()
    if not u:
        return ""
    if any(ch.isspace() for ch in u) or any(ch in u for ch in '<>"\'') or _URL_BAD.search(u):
        raise EventPageError(f"{what}에 쓸 수 없는 글자가 있습니다.")
    if not u.startswith("https://"):
        raise EventPageError(f"{what}는 https://로 시작해야 합니다.")
    try:
        parts = urlsplit(u)
    except ValueError as e:
        raise EventPageError(f"{what} 형식이 아닙니다.") from e
    if not parts.netloc:
        raise EventPageError(f"{what}는 https://로 시작해야 합니다.")
    return u


def _safe_url(url: str | None, limit: int | None = None) -> str:
    """원천 값(venue.map_url 등)을 실을 때 — https가 아니거나 limit 글자를 넘으면 버린다(오류로 막지 않음)."""
    try:
        u = check_url(url or "", "주소")
    except EventPageError:
        return ""
    return "" if limit is not None and len(u) > limit else u


def venue_map_url(event: Event) -> str:
    """i1.directions.map_url의 바탕값 — 안전한 https이고 300자 이하일 때만(웹 앱 op=config 상한, Code.gs)."""
    return _safe_url(event.venue.map_url, SRC_LIMITS["url"])


# ---- 입력 저장 ---------------------------------------------------------------------------

def merge_user_inputs(current: EventPageInputs, body: dict, *, now: datetime) -> EventPageInputs:
    """PUT inputs — 서버 칸은 저장된 값을 쓴다. 주소는 https만. 이름 공개 켜기는 동의 기록이 있어야 한다."""
    if not isinstance(body, dict):
        raise EventPageError("입력이 올바르지 않습니다.")
    data = {k: v for k, v in body.items() if k not in SERVER_FIELDS}
    base = current.model_dump(mode="json")
    base.update(data)
    try:
        new = EventPageInputs.model_validate(base)
    except ValidationError as e:
        raise EventPageError("소개 페이지 입력이 올바르지 않습니다(글자 수·형식을 확인하세요).") from e
    d = new.directions
    links = [EventPageLink(name=lk.name.strip(), url=check_url(lk.url, "링크 주소")) for lk in d.links]
    if any(not lk.name or not lk.url for lk in links):
        raise EventPageError("링크는 이름과 https 주소를 함께 넣어야 합니다.")
    upd: dict[str, Any] = {
        "apply_url": check_url(new.apply_url, "외부 신청 주소"),
        # 시간대 없는 값은 KST로 본다(웹 앱 스크립트 시간대 Asia/Seoul, event_page_export._parse_dt와 같다)
        "visible_until": (new.visible_until.replace(tzinfo=KST)
                          if new.visible_until is not None and new.visible_until.tzinfo is None
                          else new.visible_until),
        "export_base_url": check_url(new.export_base_url, "HTML 판을 올린 주소"),
        "directions": d.model_copy(update={"map_url": check_url(d.map_url, "지도 주소"), "links": links}),
    }
    if new.show_speaker_names and not current.show_speaker_names and current.speaker_consent_at is None:
        raise EventPageError("발표자 이름을 공개하려면 " + SPEAKER_CONSENT_HINT, code="speaker_consent")
    if not new.show_speaker_names:
        upd["speaker_consent_at"] = None          # 다시 켤 때 동의를 다시 받는다(E5)
    if upd["export_base_url"] != current.export_base_url:
        upd["export_verified_at"] = None          # 주소가 바뀌면 표식 확인을 다시(7-2)
    verified = current.export_verified_at if upd["export_base_url"] == current.export_base_url else None
    if new.qr_target == "export" and (verified is None or not upd["export_base_url"]):
        if "qr_target" in data and data.get("qr_target") == "export":
            raise EventPageError("HTML 판 주소를 [확인]한 뒤에 QR이 HTML 판을 가리키게 할 수 있습니다.")
        upd["qr_target"] = "webapp"
    return new.model_copy(update=upd)


def consent_speakers(folder: Path, event_id: str, *, now: datetime) -> EventPageInputs:
    """[발표자 공개 동의 확인] — 이름 공개를 켜고 동의 시각을 적는다(E5, 8장 확인 창)."""
    with lock(event_id):
        cur = read_inputs(folder)
        new = cur.model_copy(update={"show_speaker_names": True, "speaker_consent_at": now})
        write_inputs(folder, new)
    return new


def default_inputs(event: Event, folder: Path) -> EventPageInputs:
    """처음 여는 화면의 제안값(저장하지 않음). 안내 문안 값이 있으면 찾아오는 길을 한 번 채운다(4-1)."""
    inp = EventPageInputs()
    nd = notice_directions(folder)
    if nd is not None and _has_directions(nd):
        inp = inp.model_copy(update={"directions": nd, "directions_imported_sha": _notice_sha(nd)})
    return inp


# ---- 안내 문안에서 가져오기·어긋남(4-1) ----------------------------------------------------------

def notice_directions(folder: Path) -> EventPageDirections | None:
    """3단계 안내 문안 입력(outputs/notice/inputs.json) → 찾아오는 길 칸(address·parking·links·arrive_by)."""
    p = Path(folder) / "outputs" / "notice" / "inputs.json"
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    links: list[EventPageLink] = []
    for item in raw.get("links") or []:
        try:
            name, url = str(item[0]).strip()[:40], _safe_url(str(item[1]))
        except (IndexError, TypeError, KeyError):
            continue
        if name and url and len(url) <= 300:
            links.append(EventPageLink(name=name, url=url))
    arrive = str(raw.get("arrive_by") or "").strip()
    return EventPageDirections(
        address=str(raw.get("address") or "").strip()[:100],
        parking=str(raw.get("parking_note") or "").strip()[:200],
        links=links[:5],
        arrive_by=f"{arrive}까지 도착" if arrive else "",
    )


def _has_directions(d: EventPageDirections) -> bool:
    return bool(d.address or d.parking or d.links or d.arrive_by)


def _mapped(d: EventPageDirections) -> dict:
    return {"address": d.address, "parking": d.parking, "arrive_by": d.arrive_by,
            "links": [[lk.name, lk.url] for lk in d.links]}


def _notice_sha(d: EventPageDirections) -> str:
    return _sha(_mapped(d))


def directions_differ(folder: Path, inputs: EventPageInputs) -> bool:
    """안내 문안 값이 있고 소개 페이지 값과 다르며, 마지막으로 가져온 뒤 안내 문안이 바뀌었으면 참('안내 문안과 다름')."""
    nd = notice_directions(folder)
    if nd is None or not _has_directions(nd):
        return False
    if _mapped(nd) == _mapped(inputs.directions):
        return False
    return _notice_sha(nd) != inputs.directions_imported_sha


def import_directions(event: Event, folder: Path) -> EventPageInputs:
    """[안내 문안에서 가져오기] — 대응 칸만 덮는다(지도·대중교통·준비물·기타는 그대로)."""
    nd = notice_directions(folder)
    if nd is None or not _has_directions(nd):
        raise EventPageError("가져올 안내 문안 값(주소·주차·링크·도착 시각)이 없습니다.", status=409, code="page_gate")
    with lock(event.id):
        cur = read_inputs(folder) if saved(folder) else default_inputs(event, folder)
        d = cur.directions.model_copy(update={"address": nd.address, "parking": nd.parking, "links": nd.links,
                                              "arrive_by": nd.arrive_by})
        new = cur.model_copy(update={"directions": d, "directions_imported_sha": _notice_sha(nd)})
        write_inputs(folder, new)
    return new


# ---- 원천 값(3장) ---------------------------------------------------------------------------

def contact_text(event: Event, folder: Path) -> str:
    """문의처: 포스터 문의처 → 주관 부서명(모집과 같은 규칙, recruit.contact_text 재사용)."""
    from app.attendee.recruit import contact_text as _ct
    return _ct(event, folder)


def visible_until(event: Event, inputs: EventPageInputs) -> datetime:
    vu = inputs.visible_until
    if vu is not None and vu.tzinfo is None:       # 예전에 저장한 시간대 없는 값 — KST로 본다(merge_user_inputs와 같다)
        vu = vu.replace(tzinfo=KST)
    return vu or page_config.end_time(event) + VISIBLE_AFTER_END


def purge_by(event: Event, inputs: EventPageInputs) -> datetime:
    """삭제 기한 = visible_until + 60일(visible_until이 없으면 종료 + 30일 + 60일, 6-3)."""
    return visible_until(event, inputs) + PURGE_AFTER_VISIBLE


def when_text(event: Event) -> str:
    """일시 사본 문자열 = facts.when(웹 앱판 안내만 화면·HTML 판 meta exported_when과 같은 값)."""
    return page_config.when_text(event)[:FACT_LIMITS["when"]]


def _poster(folder: Path):
    try:
        from app.promo import store as ps
        return ps.read_inputs(folder, "poster")
    except Exception:   # noqa: BLE001 — 포스터 입력이 없거나 깨져도 소개 페이지는 짓는다
        return None


def poster_qr_url(folder: Path) -> str:
    p = _poster(folder)
    return ((getattr(p, "qr_url", None) or "") if p is not None else "").strip()


def recruit_inputs(folder: Path) -> RecruitPageInputs | None:
    """이 행사 모집 페이지 입력. 페이지 id가 없으면(한 번도 올리지 않음) None = '연결된 모집 없음'(2-2)."""
    try:
        from app.attendee import recruit
        rin = recruit.read_inputs(folder, strict=False)
    except Exception:   # noqa: BLE001
        return None
    return rin if rin.page_id else None


def recruit_link(folder: Path, settings: AttendeePageSettings, rin: RecruitPageInputs | None = None) -> str:
    """이 행사 모집 공개 주소(tokens.public_link 그대로). 없으면 ''."""
    rin = rin if rin is not None else recruit_inputs(folder)
    if rin is None:
        return ""
    return tokens.public_links(settings.webapp_url, rin, "recruit_page").get("apply", "")


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _talk(p) -> bool:
    """발표 행: 소속이나 주제가 있는 진행 항목(blocks/generators.talk_rows와 같은 판정)."""
    return bool((p.affiliation or "").strip() or (p.topic or "").strip())


def names_public(inputs: EventPageInputs) -> bool:
    """이름 공개 — 켰고 동의 기록이 있을 때만(E5). 동의 없이 켠 값이 파일에 있어도 내보내지 않는다."""
    return bool(inputs.show_speaker_names and inputs.speaker_consent_at is not None)


def apply_block(event: Event, folder: Path, inputs: EventPageInputs, settings: AttendeePageSettings) -> dict:
    """I1.apply — 신청 연결(부록 A-1). webapp = 이 앱 모집 주소, external = apply_url, none = 포스터 apply_text."""
    rin = recruit_inputs(folder)
    if rin is not None:
        from app.attendee import recruit
        opens, closes = page_config.window("recruit_page", event, recruit.with_defaults(event, rin))
        return {"mode": "webapp", "url": recruit_link(folder, settings, rin), "e": rin.page_id,
                "window": {"from": _iso(opens), "to": _iso(closes)}, "status": rin.status,
                "capacity": rin.capacity, "on_full": rin.on_full, "text": ""}
    if inputs.apply_url:
        return {"mode": "external", "url": inputs.apply_url, "e": "", "window": {"from": None, "to": None},
                "status": "", "capacity": None, "on_full": "close", "text": ""}
    p = _poster(folder)
    text = ((getattr(p, "apply_text", "") or "") if p is not None else "").strip()[:SRC_LIMITS["apply_text"]]
    return {"mode": "none", "url": "", "e": "", "window": {"from": None, "to": None}, "status": "",
            "capacity": None, "on_full": "close", "text": text}


def build_info(event: Event, folder: Path, inputs: EventPageInputs, settings: AttendeePageSettings, *,
               now: datetime | None = None) -> dict[str, Any]:
    """웹 앱에 싣는 사실·화면 내용 {"facts", "i1", "i2"}(부록 A-1). 명단·이름 사전을 읽지 않는다(8장).

    - 한 줄 요약은 사람이 넣은 headline만(summary를 그대로 내보내지 않음, 3장).
    - 소개글은 [확인]한 것만 빈 줄로 나눠 싣는다(확인 전이면 []).
    - owner는 이름 공개를 켜고 동의한 경우의 발표 행만, 아니면 ''(program.note는 늘 뺌).
    """
    del now                                        # 화면 판정은 Page.html이 한다(5-1) — 값만 넣는다
    dept = event.organizer.department.strip()
    contact = contact_text(event, folder)
    facts = {
        "title": event.title.strip()[:FACT_LIMITS["title"]],
        "when": when_text(event),
        "venue": event.venue.name.strip()[:FACT_LIMITS["venue"]],
        "dept": dept[:FACT_LIMITS["dept"]],
        "contact": contact[:FACT_LIMITS["contact"]],
    }
    apply = apply_block(event, folder, inputs, settings)
    capacity = apply["capacity"] if apply["mode"] == "webapp" and apply["capacity"] else event.audience.capacity
    d = inputs.directions
    i1 = {
        "v": INFO_VERSION,
        "kind_label": ("" if event.kind == "기타" else event.kind)[:SRC_LIMITS["kind_label"]],
        "starts_at": event.starts_at.isoformat(),
        "ends_at": page_config.end_time(event).isoformat(),
        "co_hosts": [c.strip()[:SRC_LIMITS["co_host"]] for c in event.organizer.co_hosts if c.strip()][:CO_HOSTS_MAX],
        "headline": inputs.headline.strip(),
        "fee": inputs.fee.strip() or "무료",
        "audience": {"text": event.audience.description.strip()[:SRC_LIMITS["audience"]], "capacity": capacity},
        "notices": [{"date": n.date.isoformat(), "text": n.text.strip()} for n in inputs.notices if n.text.strip()],
        "directions": {
            "address": d.address.strip(), "map_url": d.map_url or venue_map_url(event),
            "parking": d.parking.strip(), "transit": d.transit.strip(), "arrive_by": d.arrive_by.strip(),
            "bring": d.bring.strip(), "links": [{"name": lk.name, "url": lk.url} for lk in d.links],
            "etc": d.etc.strip(),
        },
        "event_status": inputs.event_status,
        "status_note": inputs.status_note.strip(),
        "apply": apply,
    }
    show = names_public(inputs)
    intro: list[str] = []
    if inputs.intro_confirmed_at is not None and inputs.intro.strip():
        intro = [p.strip() for p in inputs.intro.replace("\r\n", "\n").split("\n\n") if p.strip()]
        if len(intro) > INFO_MAX["intro"]:          # 문단 수 상한 — 남는 문단은 마지막 문단에 줄바꿈으로 잇는다
            intro = intro[:INFO_MAX["intro"] - 1] + ["\n".join(intro[INFO_MAX["intro"] - 1:])]
    L = SRC_LIMITS
    rows = [p for p in event.program if p.title.strip()]
    program = [{"start": p.start, "end": p.end or "", "title": p.title.strip()[:L["prog_title"]],
                "section": p.section.strip()[:L["prog_section"]], "affiliation": p.affiliation.strip()[:L["affiliation"]],
                "topic": p.topic.strip()[:L["topic"]],
                "owner": p.owner.strip()[:L["owner"]] if show and _talk(p) else ""}
               for p in rows[:INFO_MAX["program"]]]
    talks = [{"topic": p.topic.strip()[:L["topic"]], "affiliation": p.affiliation.strip()[:L["affiliation"]],
              "owner": p.owner.strip()[:L["owner"]] if show else ""} for p in rows if _talk(p)][:INFO_MAX["talks"]]
    i2 = {"v": INFO_VERSION, "intro": intro, "program": program, "talks": talks}
    return {"facts": facts, "i1": i1, "i2": i2}


def build_body(event: Event, folder: Path, inputs: EventPageInputs, settings: AttendeePageSettings,
               status: str | None = None, *, now: datetime | None = None) -> dict[str, Any]:
    """op=config 인자(page='info', 부록 A-1): {"e", "page", "status", "settings", "info": {"i1", "i2"}}.

    공개 토큰은 해시만. settings(ev 몫)·i1·i2를 각각 8,500바이트로 잰다(PageTooLarge)."""
    if not inputs.page_id:
        raise ValueError("페이지 id가 없습니다(tokens.ensure_tokens를 먼저 부르세요)")
    info = build_info(event, folder, inputs, settings, now=now)
    tok = inputs.tokens.get(ACCESS)
    settings_obj = {
        "fmt": page_config.CONFIG_FORMAT,
        "kind": KIND,
        "facts": info["facts"],
        "purge_by": purge_by(event, inputs).isoformat(),
        "visible_until": visible_until(event, inputs).isoformat(),
        "tokens": {"i": tokens.token_hash(tok)} if tok else {},
        "prev": [{"p": "i", "h": tokens.token_hash(p.token), "until": p.until.isoformat()}
                 for p in inputs.prev_tokens if p.kind == ACCESS],
        "rate": settings.rate_per_min,
    }
    body = {"e": inputs.page_id, "page": KIND, "status": status or inputs.status, "settings": settings_obj,
            "info": {"i1": info["i1"], "i2": info["i2"]}}
    page_config.check_prop_sizes({"settings": settings_obj, "i1": info["i1"], "i2": info["i2"]})
    return body


def info_bytes(body: dict) -> dict[str, int]:
    return {k: page_config.prop_bytes(body["info"][k]) for k in ("i1", "i2")}


# ---- 화면 맥락(부록 A-2 — 미리보기·HTML 판이 쓴다) ----------------------------------------------

def local_apply_state(event: Event, folder: Path, *, now: datetime) -> str:
    """로컬이 아는 신청 상태(A-2 판정 순서). 모집 연결이 없으면 'none'."""
    rin = recruit_inputs(folder)
    if rin is None:
        return "none"
    from app.attendee import recruit
    if rin.under14:
        return "closed"
    rin2 = recruit.with_defaults(event, rin)
    opens, closes = page_config.window("recruit_page", event, rin2)
    pb = page_config.purge_by("recruit_page", event, rin2)
    if pb is not None and pb < now:
        return "closed"
    if rin.status in ("draft", "test"):
        return "before"
    if rin.status == "closed":
        return "closed"
    if opens is not None and now < opens:
        return "before"
    if closes is not None and now > closes:
        return "closed"
    if rin.capacity:
        valid = recruit.read_meta(folder).remote_valid
        if valid is not None and valid >= rin.capacity:
            return "waitlist" if rin.on_full == "waitlist" else "full"
    return "open"


def ended(event: Event, inputs: EventPageInputs, *, now: datetime) -> bool:
    """안내만 화면인가(6-2 순서 3: closed 또는 visible_until 지남)."""
    return inputs.status == "closed" or visible_until(event, inputs) < now


def build_ctx(event: Event, folder: Path, inputs: EventPageInputs, settings: AttendeePageSettings, *,
              now: datetime | None, test: bool = False) -> dict[str, Any]:
    """Page.html이 그리는 ctx(A-2) — {kind, p, test, facts, label, info: I}.

    now가 None이면 HTML 판: I.now = None·apply_state = None(방문자 기기 시각과 I1.apply 사본으로 판정, A-3).
    now가 있으면 로컬 미리보기: 그 시각과 로컬이 아는 신청 상태를 넣는다. 안내만 화면은 행사명·상태·종류만."""
    info = build_info(event, folder, inputs, settings, now=now)
    if now is not None and ended(event, inputs, now=now):
        I: dict[str, Any] = {"ended": True, "event_status": inputs.event_status,
                             "kind_label": info["i1"]["kind_label"],
                             "ends_at": info["i1"]["ends_at"] or info["i1"]["starts_at"]}   # 안내 문구 고르기용
    else:
        # 키 집합은 웹 앱 publicCtx_의 p=i ctx와 같다(5-1 '키 맞춤', tests/test_event_page_gas.py). 열림 기간은 I에
        # 넣지 않는다 — 웹 앱은 판정에 쓰고, HTML 판은 event_page_export.render_html(visible=)이 따로 박는다
        I = {**info["i1"], **info["i2"], "ended": False, "apply_state": None, "now": None}
        if now is not None:
            st = local_apply_state(event, folder, now=now)
            I["apply_state"] = None if info["i1"]["apply"]["mode"] != "webapp" else st
            I["now"] = now.isoformat()
    f = info["facts"]
    # 웹 앱 ev.facts와 같은 모양(Code.gs opConfig_가 facts.dept를 organizer로 저장) — Page.html은 F.organizer를 쓴다
    facts = {"title": f.get("title", ""), "when": f.get("when", ""), "venue": f.get("venue", ""),
             "organizer": f.get("dept", ""), "contact": f.get("contact", "")}
    return {"kind": KIND, "p": "i", "test": bool(test), "facts": facts, "label": "안내", "info": I}


# ---- 관문 검사(4-2·3장·8장) ----------------------------------------------------------------

def _intro_check():
    try:
        from app.attendee import event_page_intro
        return getattr(event_page_intro, "check", None)
    except ImportError:
        return None


def free_text_findings(event: Event, folder: Path, inputs: EventPageInputs) -> list[Finding]:
    """공개 자유 글 칸(식순 주제·소속, 대상, 비용·상태 한 줄·알림, 찾아오는 길) 이름·휴대전화 검사
    (event_page_intro.free_text_findings — 내보내기 관문과 같은 함수). 그 갈래가 없거나 실패하면 []."""
    try:
        from app.attendee import event_page_intro
        fn = getattr(event_page_intro, "free_text_findings", None)
    except ImportError:
        fn = None
    if fn is None:
        return []
    try:
        return list(fn(event, folder, inputs, show_names=names_public(inputs)))
    except Exception:   # noqa: BLE001 — 검사기 실패로 화면이 깨지지 않게
        log.warning("소개 페이지 자유 글 검사 실패", exc_info=True)
        return []


def text_findings(event: Event, folder: Path, text: str, kind: str) -> list[Finding]:
    """소개글·한 줄 요약·식순 글 검사(event_page_intro.check). 그 갈래가 아직 없으면 []."""
    fn = _intro_check()
    if fn is None or not (text or "").strip():
        return []
    try:
        return list(fn(event, folder, text, kind=kind))
    except Exception:   # noqa: BLE001 — 검사기 실패로 화면이 깨지지 않게(올리기는 막지 않음)
        log.warning("소개 페이지 글 검사 실패(%s)", kind, exc_info=True)
        return []


def source_hash(event: Event) -> str:
    """소개글 바탕 사실 해시(4-1 intro_source_hash): 행사명·종류·목적·개요·식순 주제. 소개글 갈래(event_page_intro)
    에 같은 함수가 있으면 그것을 쓴다(한 곳에서 정의)."""
    try:
        from app.attendee import event_page_intro
        fn = getattr(event_page_intro, "source_hash", None)
    except ImportError:
        fn = None
    if fn is not None:
        return fn(event)
    return _sha({"title": event.title, "kind": event.kind, "purpose": event.purpose, "summary": event.summary,
                 "topics": [p.topic for p in event.program]})


def intro_stale(event: Event, inputs: EventPageInputs) -> bool:
    return bool(inputs.intro_confirmed_at and inputs.intro_source_hash and inputs.intro_source_hash != source_hash(event))


def gate_findings(event: Event, folder: Path, inputs: EventPageInputs, settings: AttendeePageSettings, *,
                  now: datetime, target: str | None = None) -> list[Finding]:
    """[페이지 올리기]·[공개]·[HTML 내보내기]를 막는 것(오류)과 알릴 것(주의·정보). 입력만으로 보는 것."""
    del settings
    out: list[Finding] = []
    err = lambda kind, msg, ex="": out.append(Finding(level="오류", kind=kind, message=msg, excerpt=ex[:80]))  # noqa: E731
    warn = lambda kind, msg: out.append(Finding(level="주의", kind=kind, message=msg))  # noqa: E731
    info = lambda kind, msg: out.append(Finding(level="정보", kind=kind, message=msg))  # noqa: E731
    from app.checks.promo import contact_findings
    contact = contact_text(event, folder)
    if not contact:
        err("문의처", "문의처(주관 부서)가 없습니다. 행사 기본정보의 주관 부서나 포스터 문의처를 넣으세요.")
    for f in contact_findings(contact):              # 소개 페이지에서는 '주의'를 '오류'로(3장)
        err("문의처", f.message)
    if inputs.show_speaker_names and inputs.speaker_consent_at is None:
        err("동의", "발표자 이름 공개를 켰는데 공개 동의 확인 기록이 없습니다. " + SPEAKER_CONSENT_HINT)
    if (target or inputs.status) == "open" and inputs.test_checked_at is None:
        err("시험 제출", "올린 주소를 휴대폰으로 열어 본 뒤 [휴대폰으로 열어 봤습니다]를 눌러야 공개할 수 있습니다.")
    # 소개글: 확인한 것만 싣는다. 확인 전이면 구간만 빠진다(막지 않음). 확인한 글이 지금 검사에 걸리면 막는다
    if inputs.intro_confirmed_at is not None and inputs.intro.strip():
        for f in text_findings(event, folder, inputs.intro, "intro"):
            if f.level == "오류":
                out.append(f.model_copy(update={"message": "소개글 · " + f.message}))
        if intro_stale(event, inputs):
            warn("확인 필요", "소개글의 바탕 사실(행사명·목적·개요·식순 주제)이 확인 뒤 바뀌었습니다. 소개글을 다시 보세요.")
    elif inputs.intro_draft.strip():
        info("확인 필요", "소개글 초안을 아직 [확인]하지 않았습니다. 확인 전에는 소개 구간을 빼고 올립니다.")
    for f in text_findings(event, folder, inputs.headline, "headline"):
        out.append(f.model_copy(update={"message": "한 줄 요약 · " + f.message}))
    show = names_public(inputs)
    for p in event.program:
        for label, text in (("순서명", p.title), ("구획", p.section)):
            for f in text_findings(event, folder, text, "program"):
                # 이름은 이름 공개가 꺼져 있을 때만 막는다(4-2 '검사 대상 넓히기'). 날짜 섞임 등의 수준은 검사기가
                # 정한다(식순 날짜는 주의, 전화·메일은 오류)
                if f.kind == "이름":
                    if show and f.level == "오류":
                        continue
                    if not show:
                        f = f.model_copy(update={"level": "오류"})
                out.append(f.model_copy(update={"message": f"식순 {label} · " + f.message}))
    out += free_text_findings(event, folder, inputs)
    if not inputs.directions.map_url and (event.venue.map_url or "").strip() and not venue_map_url(event):
        warn("확인 필요", "행사 장소의 지도 주소가 https가 아니거나 300자를 넘어 소개 페이지에 싣지 않았습니다. "
                       "찾아오는 길의 지도 주소 칸에 넣으세요.")
    if inputs.event_status in ("취소", "연기") and not inputs.status_note.strip():
        info("확인 필요", f"행사 상태가 '{inputs.event_status}'입니다. 맨 위 띠에 붙일 한 줄(예: 추후 안내)을 넣으면 좋습니다.")
    if len(event.program) > INFO_MAX["program"]:
        warn("확인 필요", f"식순이 {len(event.program)}줄입니다. 소개 페이지에는 앞 {INFO_MAX['program']}줄만 싣습니다.")
    if visible_until(event, inputs) < now:
        warn("접수 기간", "'전체 내용을 보여 줄 마지막 시각'이 이미 지났습니다. 올려도 행사 안내만 보이는 화면으로 나옵니다.")
    return out


def publish_target(inputs: EventPageInputs) -> str:
    """[페이지 올리기]가 보낼 상태 — 준비·닫힘은 시험(test)으로 올린다(publish와 같은 규칙)."""
    return inputs.status if inputs.status in ("test", "open") else "test"


def publish_gate(findings: list[Finding], inputs: EventPageInputs) -> str | None:
    """올리기를 막는 첫 오류 문구. 준비(draft)·닫힘도 [페이지 올리기(시험)]·[다시 올리기(시험)]이 같은 관문에 걸리므로
    미리 보인다 — findings는 publish_target 상태로 본 gate_findings여야 한다(build_view)."""
    del inputs
    return next((f.message for f in findings if f.level == "오류"), None)


# ---- 공간 검사(6-3) ------------------------------------------------------------------------

def space_findings(ping: webapp.PingResult, new: dict[str, int], old: dict[str, int], *, first: bool) -> list[Finding]:
    """ping의 prop_bytes·prop_quota·prop_full로 본다. 늘어날 바이트 = 새 i1+i2 − 기존 i1+i2(덮어쓰기분만)."""
    if ping.prop_bytes is None or not ping.prop_quota:
        return []
    free = ping.prop_quota - ping.prop_bytes
    grow = sum(new.values()) - sum(old.values())
    if ping.prop_full or grow > free or (first and free < FIRST_PUBLISH_MIN_FREE):
        return [Finding(level="오류", kind="웹 앱",
                        message=f"웹 앱 저장 공간이 모자랍니다(남은 {max(free, 0):,}바이트, 필요 {max(grow, 0):,}바이트). "
                                + SPACE_BLOCK)]
    if ping.prop_bytes + max(grow, 0) >= ping.prop_quota * QUOTA_WARN_RATIO:
        return [Finding(level="주의", kind="웹 앱", message=SPACE_WARN)]
    return []


def _old_bytes(meta: EventPageMeta, inputs: EventPageInputs) -> dict[str, int]:
    """웹 앱에 지금 있는 이 행사의 i1·i2 크기. 닫은 페이지는 i2가 지워졌다(6-3 '안내만이 되면 i2를 지운다')."""
    have = published_bytes(meta)
    if inputs.status in ("test", "open"):
        return have
    if inputs.status == "closed":
        return {"i1": have.get("i1", 0)}
    return {}


# ---- 올리기·확인·공개·닫기·토큰 교체(6-2·6-6) ---------------------------------------------------

def _mark(store, event_id: str, keys: set[str]) -> None:
    if store is None:
        return
    from app.docs.store import mark_tasks_in_progress
    try:
        mark_tasks_in_progress(store, event_id, MODULE, keys_only=keys)
    except Exception:   # noqa: BLE001 — 일정 파일 문제로 페이지 작업이 실패하지 않게
        log.warning("일정 업무 '진행 중' 올리기 실패(%s)", MODULE, exc_info=True)


def publish(event: Event, folder: Path, settings: AttendeePageSettings, client: webapp.WebappClient, *,
            status: Status | None = None, now: datetime | None = None, store=None,
            transform: Callable[[EventPageInputs], EventPageInputs] | None = None
            ) -> tuple[EventPageInputs, list[Finding]]:
    """[페이지 올리기](처음이면 test)·[공개](open)·다시 올리기. 관문 → ping 판 → 공간 검사 → op=config → 입력·meta.

    처음 올리면 포스터 QR을 소개 주소로 잇는다(6-4). PageGate(409)·PageTooLarge(422)·WebappError·EventPageError.
    돌려주는 것: (새 입력, 정보·주의 알림)."""
    now = now or now_kst()
    with lock(event.id):
        inputs = read_inputs(folder)
        if transform is not None:            # 공개 토큰 교체 — 웹 앱에 올리기가 성공해야 저장된다
            inputs = transform(inputs)
        # 닫은 페이지의 [다시 올리기(시험)]은 시험(test)으로 다시 연다 — 휴대폰 확인도 다시 받는다(공개는 그 뒤 [공개])
        reopen = status is None and inputs.status == "closed"
        target = status or publish_target(inputs)
        if target not in ("test", "open"):
            raise EventPageError("닫기는 [닫기]로 하세요.")
        inputs, _ = tokens.ensure_tokens(inputs, MODULE, now=now)
        assert isinstance(inputs, EventPageInputs)
        probe = inputs.model_copy(update={"status": target})
        findings = gate_findings(event, folder, probe, settings, now=now, target=target)
        page_config.ensure_publishable(findings)
        body = build_body(event, folder, inputs, settings, target, now=now)   # PageTooLarge
        ping = client.ping()
        webapp.require_same_version(ping)
        meta = read_meta(folder)
        new_bytes = info_bytes(body)
        first = meta.published_at is None
        space = space_findings(ping, new_bytes, _old_bytes(meta, inputs), first=first)
        page_config.ensure_publishable(space)
        client.config(body)
        upd: dict[str, Any] = {"status": target, "purge_by": purge_by(event, inputs)}
        if reopen:
            upd["test_checked_at"] = None
        inputs = inputs.model_copy(update=upd)
        write_inputs(folder, inputs)
        meta.published_at = now
        meta.config_sha256 = webapp_hash(body)
        meta.config_parts = {**webapp_parts(body), **{BYTES_KEYS[k]: str(n) for k, n in new_bytes.items()}}
        meta.published_when = when_text(event)
        meta.published_where = event.venue.name.strip()[:FACT_LIMITS["venue"]]
        write_meta(folder, meta)
    notes = [f for f in findings + space if f.level != "오류"]
    if reopen:
        notes.append(Finding(level="정보", kind="웹 앱",
                             message="닫았던 소개 페이지를 시험 중으로 다시 올렸습니다. 휴대폰으로 열어 본 뒤 [공개]하세요."))
    if first:
        res = link_poster_qr(event, folder, settings)
        notes += poster_notes(res, poster_state(folder, poster_qr_url(folder), settings=settings))
    _mark(store, event.id, {"event_page_setup"})
    return inputs, notes


def poster_notes(result: str, state: str | None = None) -> list[Finding]:
    """link_poster_qr 결과 알림. state: 그 뒤 포스터 QR 상태(poster_state) — 'printed'가 모집 주소인지 옛 소개 주소인지."""
    if result == "filled":
        return [Finding(level="정보", kind="QR", message="포스터 QR 주소를 행사 소개 페이지 주소로 바꿨습니다.")]
    if result == "printed":
        return [Finding(level="주의", kind="QR", message=PRINTED_STALE_NOTE if state == "stale" else PRINTED_NOTE)]
    if result == "external":
        return [Finding(level="정보", kind="QR", message=EXTERNAL_NOTE)]
    if result == "other":
        return [Finding(level="정보", kind="QR",
                        message="포스터 QR에 다른 주소가 있어 그대로 두었습니다. 바꾸려면 " + POSTER_QR_BUTTON + "를 누르세요.")]
    return []


def test_checked(event: Event, folder: Path, *, now: datetime | None = None) -> EventPageInputs:
    """[휴대폰으로 열어 봤습니다] — 서버가 test_checked_at=now를 적는다(6-2 '[공개] 관문'). 올린 뒤에만."""
    now = now or now_kst()
    with lock(event.id):
        cur = read_inputs(folder)
        if cur.status not in ("test", "open") or not cur.page_id:
            raise EventPageError("소개 페이지를 올린 뒤에 휴대폰으로 열어 볼 수 있습니다.", status=409, code="page_gate")
        new = cur.model_copy(update={"test_checked_at": now})
        write_inputs(folder, new)
    return new


def open_page(event: Event, folder: Path, settings: AttendeePageSettings, client: webapp.WebappClient, *,
              now: datetime | None = None, store=None) -> tuple[EventPageInputs, list[Finding]]:
    """[공개] — test_checked_at이 없으면 409(관문 '시험 제출')."""
    cur = read_inputs(folder)
    if not cur.page_id:
        raise EventPageError("소개 페이지를 먼저 올리세요.", status=409, code="page_gate")
    if cur.status == "closed":
        raise EventPageError("닫은 소개 페이지입니다. " + REOPEN_HINT, status=409, code="page_gate")
    if cur.test_checked_at is None:
        raise EventPageError("휴대폰으로 열어 본 뒤 [휴대폰으로 열어 봤습니다]를 눌러야 공개할 수 있습니다.",
                             status=409, code="page_gate")
    return publish(event, folder, settings, client, status="open", now=now, store=store)


def close(event: Event, folder: Path, client: webapp.WebappClient) -> tuple[EventPageInputs, list[Finding]]:
    """[닫기] — op=close {e, kind:'info'}(웹 앱이 i2를 지우고 안내만 화면). HTML 판이 있으면 직접 내리라고 알린다."""
    with lock(event.id):
        inputs = read_inputs(folder)
        if not inputs.page_id:
            raise EventPageError("아직 올리지 않은 소개 페이지입니다.", status=409, code="page_gate")
        client.close(inputs.page_id, KIND)
        inputs = inputs.model_copy(update={"status": "closed"})
        write_inputs(folder, inputs)
    notes: list[Finding] = []
    if read_meta(folder).exported_at is not None:
        notes.append(Finding(level="주의", kind="웹 앱", message="HTML 판은 앱이 닫을 수 없습니다. " + HTML_TAKE_DOWN))
    return inputs, notes


def rotate(event: Event, folder: Path, settings: AttendeePageSettings, client: webapp.WebappClient | None, *,
           now: datetime | None = None, store=None) -> tuple[EventPageInputs, list[Finding]]:
    """소개 공개 토큰 교체(옛 값은 24시간 유예). 올린 페이지면 다시 보낸다(성공해야 로컬도 바뀜). 6-6 경고를 돌려준다."""
    now = now or now_kst()

    def change(inputs: EventPageInputs) -> EventPageInputs:
        new = tokens.rotate_public_token(inputs, ACCESS, now=now)
        assert isinstance(new, EventPageInputs)
        return new

    warn = Finding(level="주의", kind="QR", message="인쇄한 포스터·현수막의 QR이 24시간 뒤 열리지 않습니다. 인쇄물을 다시 내야 합니다.")
    cur = read_inputs(folder)
    if cur.status in ("test", "open") and client is not None:
        new, notes = publish(event, folder, settings, client, status=cur.status, now=now, store=store, transform=change)
    else:
        with lock(event.id):
            new = change(read_inputs(folder))
            write_inputs(folder, new)
        notes = []
    # 포스터 QR이 옛 소개 주소면: 인쇄 기록이 없으면 새 주소로 바꾸고, 있으면 경고만(6-4·6-6)
    return new, [warn, *notes, *relink_stale_poster(event, folder, settings)]


def after_recruit_rotate(event: Event, folder: Path, settings: AttendeePageSettings,
                         client: webapp.WebappClient | None, *, now: datetime | None = None,
                         store=None) -> list[Finding]:
    """모집 토큰을 바꾼 흐름에서 부른다(6-6): 소개가 test·open이면 웹 앱판을 다시 올려 i1의 모집 주소를 갱신한다.
    HTML 판이 있으면 다시 내보내라고 알린다. 실패해도 모집 쪽 결과를 망치지 않는다(알림만 돌려줌)."""
    out: list[Finding] = []
    try:
        cur = read_inputs(folder, strict=False)
        if cur.status in ("test", "open") and cur.page_id and client is not None:
            publish(event, folder, settings, client, status=cur.status, now=now, store=store)
            out.append(Finding(level="정보", kind="웹 앱", message="행사 소개 페이지의 [신청하기] 주소도 새 모집 주소로 다시 올렸습니다."))
        if read_meta(folder).exported_at is not None:
            out.append(Finding(level="주의", kind="웹 앱",
                               message="HTML 판을 24시간 안에 다시 내보내 올려야 [신청하기]가 계속 열립니다."))
    except Exception:   # noqa: BLE001 — 모집 토큰 교체는 이미 끝났다
        log.warning("모집 토큰 교체 뒤 소개 페이지 다시 올리기 실패", exc_info=True)
        out.append(Finding(level="주의", kind="웹 앱",
                           message="행사 소개 페이지를 다시 올리지 못했습니다. 소개 페이지 화면에서 [다시 올리기]를 누르세요."))
    return out


# ---- 소개글 확인(4-2) -------------------------------------------------------------------------

def check_intro(event: Event, folder: Path, text: str, *, headline: str | None = None) -> list[Finding]:
    """소개글(+ 한 줄 요약) 검사 — 저장 없음. 길이 1,200자 초과는 여기서도 막는다."""
    out: list[Finding] = []
    if len(text or "") > 1200:
        out.append(Finding(level="오류", kind="확인 필요", message=f"소개글이 {len(text):,}자입니다. 1,200자 이하로 줄이세요."))
    out += text_findings(event, folder, text, "intro")
    if headline is not None:
        out += [f.model_copy(update={"message": "한 줄 요약 · " + f.message})
                for f in text_findings(event, folder, headline, "headline")]
    return out


def confirm_intro(event: Event, folder: Path, text: str | None, *, now: datetime | None = None) -> EventPageInputs:
    """[확인] — 검사 통과한 글만 intro로 확정한다(intro_confirmed_at·intro_source_hash). text가 없으면 초안."""
    now = now or now_kst()
    with lock(event.id):
        cur = read_inputs(folder) if saved(folder) else default_inputs(event, folder)
        body = (cur.intro_draft if text is None else text).replace("\r\n", "\n").strip()
        if not body:
            raise EventPageError("확인할 소개글이 없습니다.")
        found = check_intro(event, folder, body)
        errors = [f for f in found if f.level == "오류"]
        if errors:
            raise EventPageError("소개글 검사에 걸렸습니다: " + " / ".join(f.message for f in errors[:5]),
                                 code="intro_check", findings=errors)
        new = cur.model_copy(update={"intro": body, "intro_draft": body, "intro_confirmed_at": now,
                                     "intro_source_hash": source_hash(event)})
        write_inputs(folder, new)
    return new


def save_draft(event: Event, folder: Path, text: str) -> EventPageInputs:
    """AI 초안 저장 — intro_draft에만(확정은 늘 사람, 4-2 'MCP')."""
    with lock(event.id):
        cur = read_inputs(folder) if saved(folder) else default_inputs(event, folder)
        new = cur.model_copy(update={"intro_draft": (text or "").strip()[:4000]})
        write_inputs(folder, new)
    return new


def headline_suggestion(event: Event) -> str:
    """한 줄 요약 제안 — summary 첫 문장에서 날짜·시각·장소를 지운 값(promo/values.brief_suggestion 재사용, 3장).
    소개글 갈래(event_page_intro.headline_suggestion)가 있으면 그것(종류 머리 없이)."""
    try:
        from app.attendee import event_page_intro
        fn = getattr(event_page_intro, "headline_suggestion", None)
        if fn is not None:
            return fn(event)[:80]
    except ImportError:
        pass
    try:
        from app.promo.values import brief_suggestion
        return brief_suggestion(event)[:80]
    except Exception:   # noqa: BLE001
        return ""


# ---- 포스터 QR 연결(6-4) ----------------------------------------------------------------------

def _query(url: str) -> dict[str, str]:
    try:
        q = parse_qs(urlsplit(url).query)
    except ValueError:
        return {}
    return {k: v[0] for k, v in q.items() if v}


def info_link(folder: Path, settings: AttendeePageSettings, inputs: EventPageInputs | None = None) -> str:
    inputs = inputs if inputs is not None else read_inputs(folder, strict=False)
    return tokens.public_links(settings.webapp_url, inputs, MODULE).get(ACCESS, "")


def export_link(inputs: EventPageInputs) -> str:
    return inputs.export_base_url if inputs.export_base_url and inputs.export_verified_at is not None else ""


def qr_link(folder: Path, settings: AttendeePageSettings, inputs: EventPageInputs | None = None) -> str:
    """포스터 QR이 가리킬 주소 — qr_target='export'이고 HTML 판 주소를 확인했으면 그 주소, 아니면 웹 앱판(6-4)."""
    inputs = inputs if inputs is not None else read_inputs(folder, strict=False)
    if inputs.qr_target == "export" and export_link(inputs):
        return export_link(inputs)
    return info_link(folder, settings, inputs)


def is_event_page_url(folder: Path, url: str, inputs: EventPageInputs | None = None) -> bool:
    """이 행사 소개 주소인가 — 웹 앱판(p=i, e=소개 page_id, 토큰 무관) 또는 HTML 판 주소(export_base_url)."""
    u = (url or "").strip()
    if not u:
        return False
    inputs = inputs if inputs is not None else read_inputs(folder, strict=False)
    q = _query(u)
    if inputs.page_id and q.get("p") == "i" and q.get("e") == inputs.page_id:
        return True
    base = inputs.export_base_url.rstrip("/")
    return bool(base) and (u.rstrip("/") == base or u.startswith(base + "/"))


def is_recruit_url(folder: Path, url: str) -> bool:
    """이 행사 모집 주소인가(p=a, e=모집 page_id — 옛 토큰 포함)."""
    rin = recruit_inputs(folder)
    if rin is None:
        return False
    q = _query(url)
    return q.get("p") == "a" and q.get("e") == rin.page_id


def printed(folder: Path) -> bool:
    """포스터를 출력했거나(PromoMeta.promo_exports) QR을 넣은 현수막 품목을 '의뢰' 이후로 넘겼는가(6-4)."""
    try:
        from app.promo import store as ps
        meta = ps.read_meta(folder, "poster")
        if meta is not None and meta.promo_exports:
            return True
        banner = ps.read_inputs(folder, "banner")
        return any(i.show_qr and _BANNER_ORDER.index(i.status) >= _PRINTED_FROM for i in getattr(banner, "items", []))
    except Exception:   # noqa: BLE001 — 모르면 '인쇄함'으로 보지 않는다(바꾸기는 처음 올릴 때 한 번뿐)
        log.warning("홍보물 출력 기록 읽기 실패", exc_info=True)
        return False


def _is_webapp_info_url(url: str, inputs: EventPageInputs) -> bool:
    """이 행사 웹 앱판 소개 주소인가(p=i, e=소개 page_id — 옛 토큰 포함)."""
    q = _query(url)
    return bool(inputs.page_id) and q.get("p") == "i" and q.get("e") == inputs.page_id


def points_to_target(folder: Path, url: str, inputs: EventPageInputs,
                     settings: AttendeePageSettings | None = None) -> bool:
    """포스터 QR이 지금 가리켜야 할 주소(qr_link: 지금 토큰·지금 qr_target 판)와 같은가.

    settings가 있으면 qr_link와 글자 그대로 비교한다. 없으면(포스터·현수막 검사처럼 웹 앱 주소를 모를 때) 판과 토큰으로 본다."""
    u = (url or "").strip()
    if settings is not None:
        target = qr_link(folder, settings, inputs)
        return bool(target) and u == target
    exp = export_link(inputs)
    if inputs.qr_target == "export" and exp:
        return u.rstrip("/") == exp.rstrip("/")
    tok = inputs.tokens.get(ACCESS)
    return _is_webapp_info_url(u, inputs) and bool(tok) and _query(u).get("t") == tok


def poster_state(folder: Path, url: str, inputs: EventPageInputs | None = None, *,
                 settings: AttendeePageSettings | None = None) -> str:
    """EventPageView.poster_qr_state: event_page·stale·recruit·external·empty·other.

    event_page = 지금 QR이 가리켜야 할 주소와 정확히 같음. stale = 이 행사 소개 주소지만 옛 토큰이거나 다른 판."""
    u = (url or "").strip()
    if not u:
        return "empty"
    inputs = inputs if inputs is not None else read_inputs(folder, strict=False)
    if is_event_page_url(folder, u, inputs):
        return "event_page" if points_to_target(folder, u, inputs, settings) else "stale"
    if is_recruit_url(folder, u):
        return "recruit"
    from app.promo.qr import app_webapp_access
    if app_webapp_access(u) is None:
        return "external"
    return "other"


def link_poster_qr(event: Event, folder: Path, settings: AttendeePageSettings, *, replace: bool = False,
                   take_external: bool = False) -> str:
    """포스터 qr_url을 소개 주소로(6-4). 돌려주는 것(EventPageMeta.poster_qr와 같은 값):

    - filled: 비었거나 이 행사 모집 주소여서 바꿈(또는 replace·take_external로 사람이 고름)
    - same: 이미 같음 · printed: 인쇄·발주 기록이 있어 모집 주소를 그대로 둠
    - external: 외부 주소(구글폼 등) — 제안만. take_external이면 apply_url로 옮기고 바꾼다
    - other: 이 앱의 다른 주소 · none: 소개 주소가 없거나 포스터 입력을 못 씀
    """
    inputs = read_inputs(folder, strict=False)
    target = qr_link(folder, settings, inputs)
    if not target:
        return "none"
    cur = poster_qr_url(folder)
    if cur == target:
        result = "same"
    elif not cur:
        result = "fill"
    elif is_recruit_url(folder, cur) or is_event_page_url(folder, cur, inputs):
        # 모집 주소 또는 옛 소개 주소(바꾸기 전 주소·다른 판) — 인쇄 기록이 없거나 사람이 고르면 바꾼다
        result = "fill" if replace or not printed(folder) else "printed"
    elif poster_state(folder, cur, inputs) == "external":
        if take_external:
            ext = _safe_url(cur)
            if not ext:
                raise EventPageError("포스터 QR의 외부 주소가 https가 아니라 [신청하기]로 옮길 수 없습니다.")
            if recruit_inputs(folder) is None:
                with lock(event.id):
                    ci = read_inputs(folder)
                    write_inputs(folder, ci.model_copy(update={"apply_url": ext}))
            result = "fill"
        else:
            result = "fill" if replace else "external"
    else:
        result = "fill" if replace else "other"
    if result == "fill":
        result = _write_poster_qr(event, folder, target)
    try:
        with lock(event.id):
            meta = read_meta(folder)
            meta.poster_qr = result
            write_meta(folder, meta)
    except Exception:   # noqa: BLE001
        log.warning("포스터 QR 결과 기록 실패", exc_info=True)
    return result


def relink_stale_poster(event: Event, folder: Path, settings: AttendeePageSettings) -> list[Finding]:
    """포스터 QR이 옛 소개 주소(stale)면 — 인쇄 기록이 없으면 새 주소로 바꾸고, 있으면 경고만(소개 주소 바꾸기·
    'QR이 가리킬 판' 저장 뒤에 부른다). 실패해도 알림만."""
    try:
        inputs = read_inputs(folder, strict=False)
        cur = poster_qr_url(folder)
        if not cur or poster_state(folder, cur, inputs, settings=settings) != "stale":
            return []
        if printed(folder):
            return [Finding(level="주의", kind="QR", message=PRINTED_STALE_NOTE)]
        target = qr_link(folder, settings, inputs)
        if not target:
            return []
        res = _write_poster_qr(event, folder, target)
        with lock(event.id):
            meta = read_meta(folder)
            meta.poster_qr = res
            write_meta(folder, meta)
    except Exception:   # noqa: BLE001 — 포스터 쪽 문제로 소개 페이지 작업이 실패하지 않게
        log.warning("포스터 QR 다시 잇기 실패", exc_info=True)
        return []
    if res != "filled":
        return []
    return [Finding(level="정보", kind="QR",
                    message="포스터 QR 주소를 지금 소개 주소로 바꿨습니다. 이미 만든 포스터·현수막·슬라이드에 '바뀜'이 뜨면 다시 만드세요.")]


def _write_poster_qr(event: Event, folder: Path, link: str) -> str:
    try:
        from app.promo import store as ps
        with ps.artifact_lock(event.id, "poster"):
            cur = ps.read_inputs(folder, "poster", strict=True)
            ps.write_inputs(folder, "poster", cur.model_copy(update={"qr_url": link}))
        return "filled"
    except Exception:   # noqa: BLE001 — 포스터 입력이 깨졌으면 소개 쪽은 계속 간다
        log.warning("포스터 QR 연결 실패", exc_info=True)
        return "none"


def qr_findings(folder: Path, settings: AttendeePageSettings, inputs: EventPageInputs) -> list[Finding]:
    """화면 알림: 포스터 QR이 옛 소개 주소, 저장한 진행 슬라이드 QR 장이 모집 주소(6-4 '슬라이드')."""
    out: list[Finding] = []
    link = info_link(folder, settings, inputs)
    cur = poster_qr_url(folder)
    if cur and poster_state(folder, cur, inputs, settings=settings) == "stale":
        out.append(stale_finding(cur, inputs))
    if link:
        try:
            from app.promo import store as ps
            slides = getattr(ps.read_inputs(folder, "slides"), "slides", [])
        except Exception:   # noqa: BLE001
            slides = []
        if any(s.kind == "QR" and s.qr_url and is_recruit_url(folder, s.qr_url) for s in slides):
            out.append(Finding(level="정보", kind="QR",
                               message="저장한 진행 슬라이드의 QR 장이 모집 주소입니다. 진행 슬라이드 화면에서 QR 장 주소를 "
                                       "소개 주소로 고치는 것을 고려하세요."))
    return out


def _old_token(url: str, inputs: EventPageInputs) -> bool:
    """웹 앱판 소개 주소인데 지금 토큰이 아님(바꾸기 전 주소)."""
    return _is_webapp_info_url(url, inputs) and _query(url).get("t") != inputs.tokens.get(ACCESS)


def stale_finding(url: str, inputs: EventPageInputs) -> Finding:
    """포스터 QR이 옛 소개 주소(stale)일 때 알림 — 바꾸기 전 주소면 '주의'(24시간 뒤 막힘), 다른 판이면 '정보'."""
    if _old_token(url, inputs):
        return Finding(level="주의", kind="QR",
                       message="포스터 QR이 옛 소개 주소(바꾸기 전 주소)를 가리킵니다. 옛 주소는 24시간 뒤 열리지 않습니다. "
                               + POSTER_QR_BUTTON + "를 누른 뒤 포스터·현수막을 다시 내세요.")
    return Finding(level="정보", kind="QR",
                   message="포스터 QR이 'QR이 가리킬 판'과 다른 판의 소개 주소를 가리킵니다. 맞추려면 " + POSTER_QR_BUTTON
                           + "를 누르세요.")


def unpublished_qr_warning(folder: Path, url: str | None) -> str | None:
    """포스터·현수막 출력·지시서 때 QR 경고 문구(6-4 '공개 전 인쇄 경고'). 없으면 None.

    - 웹 앱판 소개 주소이고 시험 중(test)이면 '시험 중 띠' 경고(HTML 판에는 띠가 없어 경고하지 않음)
    - 닫은 페이지면 닫힘 안내, 옛 소개 주소(바꾸기 전 주소)면 24시간 뒤 막힘 경고"""
    inputs = read_inputs(folder, strict=False)
    u = (url or "").strip()
    if not u or not is_event_page_url(folder, u, inputs):
        return None
    if _old_token(u, inputs):
        return stale_finding(u, inputs).message
    if inputs.status == "closed":
        return "소개 페이지를 닫은 상태입니다 — QR로 들어오면 행사 안내만 보입니다. " + REOPEN_HINT
    if inputs.status == "test" and _is_webapp_info_url(u, inputs):
        return "아직 공개 전 — QR로 들어오면 '시험 중' 띠가 보입니다. 인쇄·발주 전에 [공개]하세요."
    return None


# ---- 바뀜(9장) --------------------------------------------------------------------------------

def _sha(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                                     default=str).encode("utf-8")).hexdigest()


def _strip_live(i1: dict) -> dict:
    """웹 앱판 판정용 i1 — 모집 창·상태는 웹 앱이 실시간으로 읽으므로 뺀다(6-5)."""
    apply = {k: v for k, v in (i1.get("apply") or {}).items() if k not in ("window", "status")}
    return {**i1, "apply": apply}


# 부분 이름 → (윗단 칸, settings 칸, facts 칸, i1 칸, i2 칸). 어느 부분에도 없는 칸은 '페이지 형식'에(놓치지 않게)
PARTS: dict[str, tuple[tuple[str, ...], ...]] = {
    "일시": ((), (), ("when",), ("starts_at", "ends_at"), ()),
    "장소": ((), (), ("venue",), (), ()),
    "행사 사실": ((), (), ("title", "dept"), ("kind_label", "co_hosts", "audience"), ()),
    "소개 내용": ((), (), (), ("headline", "fee", "event_status", "status_note"), ("intro",)),
    "알림": ((), (), (), ("notices",), ()),
    "찾아오는 길": ((), (), (), ("directions",), ()),
    "문의처": ((), (), ("contact",), (), ()),
    "일정·발표": ((), (), (), (), ("program", "talks")),
    "신청 연결": ((), (), (), ("apply",), ()),
    "공개 기간": ((), ("visible_until", "purge_by"), (), (), ()),
    "공개 주소": ((), ("tokens", "prev"), (), (), ()),
    "페이지 형식": (("e", "page"), ("fmt", "kind", "rate"), (), ("v",), ("v",)),
}
CATCH_ALL = "페이지 형식"


def _parts(view: dict) -> dict[str, str]:
    top, st, facts = view["top"], view["settings"], view["facts"]
    i1, i2 = view["i1"], view["i2"]
    seen = {"top": set(), "settings": {"facts"}, "facts": set(), "i1": set(), "i2": set()}
    out: dict[str, str] = {}
    for name, (t, s, f, a, b) in PARTS.items():
        seen["top"] |= set(t)
        seen["settings"] |= set(s)
        seen["facts"] |= set(f)
        seen["i1"] |= set(a)
        seen["i2"] |= set(b)
        out[name] = _sha([{k: top.get(k) for k in t}, {k: st.get(k) for k in s}, {k: facts.get(k) for k in f},
                          {k: i1.get(k) for k in a}, {k: i2.get(k) for k in b}])
    rest = [{k: v for k, v in top.items() if k not in seen["top"]},
            {k: v for k, v in st.items() if k not in seen["settings"]},
            {k: v for k, v in facts.items() if k not in seen["facts"]},
            {k: v for k, v in i1.items() if k not in seen["i1"]},
            {k: v for k, v in i2.items() if k not in seen["i2"]}]
    if any(rest):
        out[CATCH_ALL] = _sha([out[CATCH_ALL], rest])
    return out


def _webapp_view(body: dict) -> dict:
    st = dict(body.get("settings") or {})
    return {"top": {k: v for k, v in body.items() if k not in ("status", "settings", "info")},
            "settings": st, "facts": st.get("facts") or {},
            "i1": _strip_live(body["info"]["i1"]), "i2": body["info"]["i2"]}


def webapp_hash(body: dict) -> str:
    """올린 본문 해시(status·모집 창·상태 뺌) — meta.config_sha256."""
    return _sha(_webapp_view(body))


def webapp_parts(body: dict) -> dict[str, str]:
    return _parts(_webapp_view(body))


def export_basis(event: Event, folder: Path, inputs: EventPageInputs, settings: AttendeePageSettings) -> dict:
    """HTML 판이 담는 값(모집 창·상태 포함, 공개 토큰·page_id 없음). 내보낼 때 이 해시를 meta.export_sha256에."""
    info = build_info(event, folder, inputs, settings)
    return {"top": {"noindex": inputs.noindex, "base_url": inputs.export_base_url,
                    "marker": inputs.export_marker},
            "settings": {"visible_until": visible_until(event, inputs).isoformat()},
            "facts": info["facts"], "i1": info["i1"], "i2": info["i2"]}


def export_fingerprint(event: Event, folder: Path, inputs: EventPageInputs,
                       settings: AttendeePageSettings) -> tuple[str, dict[str, str]]:
    """HTML 판 (해시, 부분 해시). event_page_export.content_parts·content_hash가 원천(내보내기가 같은 값을 meta에
    적는다). 그 갈래가 없으면 이 모듈의 보기(export_basis)로 잰다."""
    try:
        from app.attendee import event_page_export as ex
        cp, ch = ex.content_parts, ex.content_hash
    except (ImportError, AttributeError):
        cp = ch = None
    if cp is not None and ch is not None:
        built = build_info(event, folder, inputs, settings)
        parts = cp(built, inputs, visible=visible_until(event, inputs))
        return ch(parts), parts
    basis = export_basis(event, folder, inputs, settings)
    parts = _parts(basis)
    parts["모집 창·상태"] = _sha((basis["i1"].get("apply") or {}).get("window")) + _sha(
        (basis["i1"].get("apply") or {}).get("status"))
    return _sha(basis), parts


def ensure_marker(event: Event, folder: Path) -> str:
    """HTML 판 행사 표식(7-2) — 없으면 무작위로 만든다(page_id가 아님)."""
    with lock(event.id):
        cur = read_inputs(folder) if saved(folder) else default_inputs(event, folder)
        if cur.export_marker:
            return cur.export_marker
        marker = "m" + secrets.token_urlsafe(12)
        write_inputs(folder, cur.model_copy(update={"export_marker": marker}))
    return marker


def note_exported(event: Event, folder: Path, settings: AttendeePageSettings, *, now: datetime | None = None,
                  export_dir: str = "") -> EventPageMeta:
    """HTML 판을 내보낸 뒤 부른다: 해시·부분 해시·일시·장소 사본·폴더 이름을 meta에(9장)."""
    now = now or now_kst()
    inputs = read_inputs(folder, strict=False)
    sha, parts = export_fingerprint(event, folder, inputs, settings)
    with lock(event.id):
        meta = read_meta(folder)
        meta.exported_at = now
        meta.export_sha256 = sha
        meta.export_parts = parts
        meta.exported_when = when_text(event)
        meta.exported_where = event.venue.name.strip()[:FACT_LIMITS["venue"]]
        if export_dir:
            meta.export_dir = export_dir
        write_meta(folder, meta)
    return meta


def mark_verified(event: Event, folder: Path, url: str, *, now: datetime | None = None) -> EventPageInputs:
    """[확인] 통과 — export_base_url을 그 주소로, export_verified_at=now(7-2)."""
    now = now or now_kst()
    u = check_url(url, "HTML 판을 올린 주소")
    if not u:
        raise EventPageError("확인할 주소를 넣으세요.")
    with lock(event.id):
        cur = read_inputs(folder)
        write_inputs(folder, cur.model_copy(update={"export_base_url": u, "export_verified_at": now}))
    return read_inputs(folder)


def webapp_hits(event: Event, folder: Path, settings: AttendeePageSettings) -> list:
    """웹 앱판 바뀜 조각(changes/pages.py가 부른다). 올린 적 없음·draft·closed·본문을 못 지음이면 []."""
    from app.changes._core import Hit
    meta = read_meta(folder)
    inputs = read_inputs(folder, strict=False)
    if not meta.config_sha256 or inputs.status not in ("test", "open"):
        return []
    try:
        body = build_body(event, folder, inputs, settings, inputs.status)
    except (ValueError, TypeError, KeyError, page_config.PageTooLarge):
        return []
    if webapp_hash(body) == meta.config_sha256:
        return []
    if meta.config_parts:
        now = webapp_parts(body)
        names = [n for n in PARTS if now.get(n) != meta.config_parts.get(n)]
        if names:
            return [Hit("올린 페이지", n, "republish") for n in names]
    return [Hit("올린 페이지", "올린 페이지 바뀜", "republish", whole=True)]


def export_changed(event: Event, folder: Path, settings: AttendeePageSettings) -> bool:
    meta = read_meta(folder)
    if not meta.export_sha256:
        return False
    try:
        sha, _ = export_fingerprint(event, folder, read_inputs(folder, strict=False), settings)
    except (ValueError, TypeError, KeyError):
        return False
    return sha != meta.export_sha256


def export_hits(event: Event, folder: Path, settings: AttendeePageSettings) -> list:
    from app.changes._core import Hit
    if not export_changed(event, folder, settings):
        return []
    return [Hit("내보낸 파일", "HTML 판", "reexport")]


def judge_hits(event: Event, folder: Path, settings: AttendeePageSettings) -> list:
    """웹 앱판(republish)과 HTML 판(reexport)을 따로 본다(9장 표)."""
    return [*webapp_hits(event, folder, settings), *export_hits(event, folder, settings)]


def notice_suggestions(event: Event, folder: Path, inputs: EventPageInputs, *,
                       now: datetime | None = None) -> list[EventPageNotice]:
    """일시·장소가 올린(내보낸) 뒤 바뀌었으면 알림 초안(9장). 옛 값은 meta 사본, 없으면 옛 값 없이."""
    now = now or now_kst()
    meta = read_meta(folder)
    if not (meta.config_sha256 and inputs.status in ("test", "open")) and not meta.export_sha256:
        return []
    when_now, where_now = when_text(event), event.venue.name.strip()[:FACT_LIMITS["venue"]]
    if meta.config_sha256 and inputs.status in ("test", "open"):
        old_when, old_where, parts = meta.published_when, meta.published_where, meta.config_parts
        cur_parts = _parts(_fake_view(event, folder))
    else:
        old_when, old_where, parts = meta.exported_when, meta.exported_where, meta.export_parts
        cur_parts = _parts(_fake_view(event, folder))
    today: date = (now.astimezone(KST) if now.tzinfo else now).date()
    texts: list[str] = []
    if old_where and old_where != where_now:
        texts.append(f"장소가 {old_where}에서 {where_now}로 바뀌었습니다.")
    elif not old_where and parts.get("장소") and parts.get("장소") != cur_parts.get("장소"):
        texts.append(f"장소가 {where_now}로 바뀌었습니다.")
    if old_when and old_when != when_now:
        texts.append(f"일시가 {old_when}에서 {when_now}로 바뀌었습니다.")
    elif not old_when and parts.get("일시") and parts.get("일시") != cur_parts.get("일시"):
        texts.append(f"일시가 {when_now}로 바뀌었습니다.")
    have = {n.text for n in inputs.notices}
    return [EventPageNotice(date=today, text=t[:NOTICE_TEXT_MAX]) for t in texts if t[:NOTICE_TEXT_MAX] not in have]


def _fake_view(event: Event, folder: Path) -> dict:
    """일시·장소 부분 해시만 쓰려고 지은 보기(사실 칸만 정확하면 된다)."""
    facts = {"when": page_config.when_text(event)[:FACT_LIMITS["when"]],
             "venue": event.venue.name.strip()[:FACT_LIMITS["venue"]]}
    i1 = {"starts_at": event.starts_at.isoformat(), "ends_at": page_config.end_time(event).isoformat()}
    return {"top": {}, "settings": {}, "facts": facts, "i1": i1, "i2": {}}


# ---- 화면 응답 --------------------------------------------------------------------------------

def view_findings(event: Event, folder: Path, inputs: EventPageInputs, settings: AttendeePageSettings, *,
                  now: datetime) -> list[Finding]:
    out = gate_findings(event, folder, inputs, settings, now=now)
    out += qr_findings(folder, settings, inputs)
    rin = recruit_inputs(folder)
    if inputs.event_status in ("취소", "연기") and rin is not None and rin.status in ("test", "open"):
        out.append(Finding(level="정보", kind="접수 기간",
                           message=f"행사가 '{inputs.event_status}' 상태입니다. 모집 페이지 [접수 닫기]를 권합니다."))
    if rin is None and not inputs.apply_url and apply_block(event, folder, inputs, settings)["mode"] == "none" \
            and not apply_block(event, folder, inputs, settings)["text"]:
        out.append(Finding(level="정보", kind="확인 필요",
                           message="신청 주소가 없습니다. 모집 페이지를 올리거나 외부 신청 주소·포스터 신청 방법을 넣으세요."))
    meta = read_meta(folder)
    if meta.exported_at is not None and export_changed(event, folder, settings):
        out.append(Finding(level="주의", kind="웹 앱",
                           message="HTML 판이 지금 내용과 다릅니다. 다시 내보내 올려 주세요. 다시 올린 뒤 카카오 공유 디버거"
                                   "(developers.kakao.com 도구 > 공유 디버거)에서 [캐시 초기화]를 누르세요."))
    if meta.exported_at is not None and inputs.status == "closed":
        out.append(Finding(level="주의", kind="웹 앱", message="소개 페이지를 닫았습니다. " + HTML_TAKE_DOWN))
    link = info_link(folder, settings, inputs)
    if link:
        from app.promo import qr as pq
        out += [f for f in pq.url_findings(link) if f.level != "정보"]
    return out


def _export_dir_name(folder: Path, meta: EventPageMeta) -> str:
    """화면에 보일 HTML 판 폴더 이름(경로가 아니라 이름만). 지워졌으면 ''."""
    name = Path(meta.export_dir or "").name
    return name if name and (export_root(folder) / name).is_dir() else ""


def build_view(event: Event, folder: Path, settings: AttendeePageSettings, *, now: datetime | None = None,
               store=None, running_job: str | None = None) -> EventPageView:
    """GET …/pages/event_page — 네트워크 호출 없음."""
    del store
    now = now or now_kst()
    inputs = read_inputs(folder, strict=False) if saved(folder) else default_inputs(event, folder)
    meta = read_meta(folder)
    findings = view_findings(event, folder, inputs, settings, now=now)
    target = publish_target(inputs)
    gate = publish_gate(gate_findings(event, folder, inputs.model_copy(update={"status": target}), settings,
                                      now=now, target=target), inputs)
    from app import changes as ch
    cur = poster_qr_url(folder)
    link = info_link(folder, settings, inputs)
    return EventPageView(
        inputs=inputs, status=inputs.status, link=link or None, export_link=export_link(inputs) or None,
        qr_link=qr_link(folder, settings, inputs) or None, poster_qr_url=cur,
        poster_qr_state=poster_state(folder, cur, inputs, settings=settings),   # type: ignore[arg-type]
        printed=printed(folder), recruit_linked=recruit_inputs(folder) is not None,
        apply_state=local_apply_state(event, folder, now=now),   # type: ignore[arg-type]
        published_at=meta.published_at, exported_at=meta.exported_at, export_dir=_export_dir_name(folder, meta),
        changes=ch.changes(event, folder, MODULE), export_changed=export_changed(event, folder, settings),
        notice_suggestions=notice_suggestions(event, folder, inputs, now=now),
        directions_differ=directions_differ(folder, inputs), intro_stale=intro_stale(event, inputs),
        headline_suggestion="" if inputs.headline else headline_suggestion(event),
        publish_gate=gate, findings=findings, running_job=running_job)
