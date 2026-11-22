"""보내기 전 검사·미리보기·상황 정보(동료 PC, docs/stage7-design.md 3-3-3·5-3, S8·S17).

요청 글은 관리자의 구글 시트(국외)로 가므로 보내기 **전에** 이 PC에서 본다.

| 수준 | 무엇 |
|---|---|
| 막음(block) | 전화·메일·주민번호·카드번호·차량번호 형태(`privacy/patterns.py`), **이 PC 행사 명단 이름 사전 일치**, 빈 본문, 2,000자 초과 |
| 경고(warn) | 학번꼴(유효한 YYYYMMDD 날짜는 뺌), `제N회 …`꼴 행사명, '이름 + 경칭' 꼴 — 경칭 꼴은 확인하면 이름 부분을 '○○○'로 바꿔 보낸다 |

미리보기의 `text`가 곧 보내는 글이다(경칭 꼴은 늘 ○○○로 바뀐 글을 보인다). 경고가 있으면 `confirm_warnings`가 참이어야
보낸다. 상황 정보(체크로 포함)는 코드가 짓는다: 앱 판·OS·화면 경로 **틀**(행사 id 등은 ':id')·모듈 id·최근 오류 **코드**.
행사 id·행사 폴더 경로·오류 메시지 본문은 넣지 않는다(S17).
"""
from __future__ import annotations

import platform
import re
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field

from app.contracts import FRContext, FRKind, Settings
from app.feedback import organize as og
from app.feedback import textcheck as tc
from app.privacy.patterns import CAR, CARD, EMAIL, PHONE, RRN

TEXT_MAX = 2000
ERROR_CODE_RE = re.compile(r"^[a-z_]{1,40}$")
SID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$")

NOTICE = ("요청은 요청자 구분 번호와 함께 관리자의 구글 시트(국외)에 보관되고, 관리자가 고른 AI로 분류됩니다. 시트의 요청 글은 "
          "관리자가 가져가면 지워지고 상태 행은 최종 처리 90일 뒤 지워집니다. 관리자 PC의 원문은 최종 처리 1년 뒤 지워집니다. "
          "채택된 내용만 요약해 개발 이슈로 옮깁니다. 사람 이름·연락처·실제 행사명은 적지 마세요 — '○○ 설명회'처럼 현상만 "
          "적어 주세요.")
CONSENT_STATE = "동의 여부 확인 전 — 미리 알리고 씀"      # 동의가 필요한지는 부서 확인(Q-R3·Q-R4) 전까지(3-3-3)

_SHAPE_NAMES = {RRN: "주민번호", CARD: "카드번호", EMAIL: "메일 주소", PHONE: "전화번호", CAR: "차량번호"}


class DraftIn(BaseModel):
    """요청 탭 입력. 모델 제약은 느슨하게 두고 검사가 위치와 함께 알린다(검증 오류 문구로 값이 새지 않게)."""
    kind_user: FRKind | None = None                               # 고르지 않아도 된다(1.8) — kind_of()
    module_hint: str | None = None
    text: str = Field(default="", max_length=20_000)              # 사람이 쓴 원문
    organized: og.Organized | None = None                          # [AI로 정리] 뒤 사람이 고친 요청서 — 원문과 함께 보낸다
    include_context: bool = False
    route: str | None = Field(default=None, max_length=500)       # 화면이 아는 지금 경로(서버가 틀로 바꾼다)
    module: str | None = Field(default=None, max_length=80)
    last_error_code: str | None = Field(default=None, max_length=80)
    confirm_warnings: bool = False
    sid: str | None = Field(default=None, max_length=64)          # 시간 초과 뒤 다시 보내기 중복 막기(같은 값을 다시 보냄)


class CheckView(BaseModel):
    ok: bool                       # 지금 보낼 수 있음(막음 없음, 경고는 확인됨)
    blocked: bool
    needs_confirm: bool            # 경고가 있고 아직 확인하지 않음
    hits: list[tc.Hit]
    text: str                      # 보낼 글 = 미리보기(경칭 꼴은 ○○○로 바뀜)
    length: int
    context: FRContext | None = None
    notice: str = NOTICE
    consent_state: str = CONSENT_STATE


# ---- 이 PC 행사 명단 이름 사전 ---------------------------------------------------------------------

def _event_people(folder: Path) -> list[str]:
    from app.docs.store import read_names
    from app.roster import store as roster_store
    out: list[str] = []
    try:
        names = read_names(folder)
        out += list(names.guests.values()) + [names.mc] + list(names.mask)
    except Exception:   # noqa: BLE001 — 한 행사 파일이 깨져도 검사는 이어 간다(이름이 빠질 뿐)
        pass
    try:
        roster = roster_store.read_optional(folder)
    except Exception:   # noqa: BLE001
        roster = None
    if roster is not None:
        for a in roster.attendees:
            out += [a.name, a.name_en]
    return out


def pc_names(settings: Settings) -> list[str]:
    """이 PC 행사 폴더 전체의 명단 이름(참석자 성명·영문 성명, 내빈·사회자, 행사별 이름 사전). 폴더가 없으면 빈 목록."""
    root = settings.events_root
    if not root or not Path(root).is_dir():
        return []
    from app.events.store import EventStore
    out: list[str] = []
    try:
        rows = EventStore(Path(root)).list()
    except Exception:   # noqa: BLE001
        return []
    for _ev, name in rows:
        out += _event_people(Path(root) / name)
    return list(dict.fromkeys(n.strip() for n in out if n and len(n.strip()) >= 2))


def pc_event_titles(settings: Settings) -> list[str]:
    """이 PC 행사 이름(관리자 쪽 이슈 게이트의 '행사명'). 4자 이상만."""
    root = settings.events_root
    if not root or not Path(root).is_dir():
        return []
    from app.events.store import EventStore
    try:
        rows = EventStore(Path(root)).list()
    except Exception:   # noqa: BLE001
        return []
    return list(dict.fromkeys(ev.title.strip() for ev, _ in rows if ev.title and len(ev.title.strip()) >= 4))


# ---- 상황 정보 --------------------------------------------------------------------------------------

@lru_cache(maxsize=1)
def app_version() -> str:
    """앱 판(git 커밋 앞 7자). 저장소가 아니면 'unknown'. git을 실행하지 않고 .git 파일만 읽는다."""
    root = Path(__file__).resolve().parents[3]
    git = root / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref:"):
            ref = head.split(":", 1)[1].strip()
            p = git / ref
            if p.is_file():
                sha = p.read_text(encoding="utf-8").strip()
            else:
                sha = ""
                packed = git / "packed-refs"
                if packed.is_file():
                    for line in packed.read_text(encoding="utf-8").splitlines():
                        parts = line.split()
                        if len(parts) == 2 and parts[1] == ref:
                            sha = parts[0]
        else:
            sha = head
    except OSError:
        return "unknown"
    return sha[:7] if re.fullmatch(r"[0-9a-f]{7,64}", sha or "") else "unknown"


def os_label() -> str:
    sysname = platform.system()
    if sysname == "Darwin":
        ver = platform.mac_ver()[0]
        label = f"macOS {ver}" if ver else "macOS"
    elif sysname == "Windows":
        label = f"Windows {platform.release()}"
    else:
        label = sysname or "unknown"
    return re.sub(r"[^A-Za-z0-9 ._-]", "", label)[:40] or "unknown"


_ID_SEG = re.compile(r"^(?:[a-z]{1,3}_[A-Za-z0-9]{6,}|[A-Za-z0-9_-]{16,}|[0-9]+)$")
_OK_SEG = re.compile(r"^[a-z0-9_-]{1,40}$")


def route_template(route: str | None) -> str:
    """화면 경로 → 틀. '/events/e_01…/docs/plan?x=1' → '/events/:id/docs/plan'. 행사 id·숫자·긴 무작위 글은 ':id',
    그 밖의 글(한글·대문자 등 값이 섞일 수 있는 조각)은 ':x'. 질의·조각은 버린다(S17)."""
    path = (route or "/").split("?", 1)[0].split("#", 1)[0]
    segs = [s for s in path.split("/") if s]
    out: list[str] = []
    prev = ""
    for seg in segs[:12]:
        if prev == "events" and seg != "new":
            seg = ":id"
        elif _ID_SEG.fullmatch(seg):
            seg = ":id"
        elif not _OK_SEG.fullmatch(seg):
            seg = ":x"
        out.append(seg)
        prev = seg
    return ("/" + "/".join(out))[:80]


def module_ids() -> set[str]:
    from app.modules.registry import all_modules
    return {m.id for m in all_modules()}


def valid_module_hint(hint: str | None) -> str | None:
    """등록부 id 또는 None. 아니면 ValueError(S19)."""
    if hint in (None, ""):
        return None
    if hint not in module_ids():
        raise ValueError("관련 모듈은 목록에서 고르세요.")
    return hint


def build_context(route: str | None, module: str | None, last_error_code: str | None) -> FRContext:
    mod = module if module in module_ids() else None
    code = last_error_code if last_error_code and ERROR_CODE_RE.fullmatch(last_error_code) else None
    return FRContext(app_version=app_version(), os=os_label(), route=route_template(route), module=mod,
                     last_error_code=code)


# ---- 검사 -------------------------------------------------------------------------------------------

def scan(text: str, names: list[str]) -> list[tc.Hit]:
    hits: list[tc.Hit] = []
    if not text.strip():
        hits.append(tc.Hit(kind="빈 본문", level="block", start=0, end=0, excerpt=""))
    if len(text) > TEXT_MAX:
        hits.append(tc.Hit(kind="길이", level="block", start=TEXT_MAX, end=len(text),
                           excerpt=f"{len(text)}자 — {TEXT_MAX}자까지 보낼 수 있습니다"))
    for kind, s, e in tc.shape_spans(text):
        hits.append(tc.hit(_SHAPE_NAMES.get(kind, kind), "block", text, s, e))
    name_spans = tc.dict_spans(text, names)
    for s, e in name_spans:
        hits.append(tc.hit("명단 이름", "block", text, s, e))
    for s, e in tc.student_id_spans(text):
        hits.append(tc.hit("학번꼴", "warn", text, s, e))
    for s, e in tc.round_event_spans(text):
        hits.append(tc.hit("행사명꼴", "warn", text, s, e))
    for s, e in tc.honorific_name_spans(text):
        if any(s < ne and ns < e for ns, ne in name_spans):
            continue   # 이미 명단 이름으로 막힘
        hits.append(tc.hit("이름 + 경칭", "warn", text, s, e, replace_with=tc.REDACT))
    return sorted(hits, key=lambda h: (h.start, h.end))


def kind_of(draft: DraftIn) -> FRKind:
    """보낼 종류: 사람이 고른 것 → 요청서의 종류 추정 → 기능 추가."""
    if draft.kind_user:
        return draft.kind_user
    if draft.organized is not None and draft.organized.kind_guess:
        return draft.organized.kind_guess
    return "feature"


def final_text(draft: DraftIn) -> str:
    """보낼 최종 글(정규화 전): 요청서가 있으면 정리본 + 원문(봉투 판 2), 없으면 원문."""
    if draft.organized is None or og.is_empty(draft.organized):
        return draft.text
    return og.compose(draft.organized, tc.clean_for_send(draft.text))


def check(draft: DraftIn, settings: Settings) -> CheckView:
    """미리보기. `text`가 보낼 글이다. module_hint가 등록부 id가 아니면 ValueError.
    검사는 최종 글(정리본 + 원문)에 돌린다 — AI가 만든 글에도 개인정보가 없어야 보낸다."""
    valid_module_hint(draft.module_hint)
    # 요청함(Code.gs cleanText_)이 저장 전에 하는 정규화를 먼저 한다 — 검사한 글 = 보내는 글 = 시트에 남는 글(S8)
    text = tc.clean_for_send(final_text(draft))
    hits = scan(text, pc_names(settings))
    if text and not tc.clean_for_send(draft.text):
        hits.insert(0, tc.Hit(kind="빈 원문", level="block", start=0, end=0,
                              excerpt="원문 칸이 비었습니다 — 정리본만 보낼 수는 없습니다"))
    blocked = any(h.level == "block" for h in hits)
    warns = [h for h in hits if h.level == "warn"]
    out = tc.apply_replacements(text, warns)
    needs_confirm = bool(warns) and not draft.confirm_warnings
    ctx = build_context(draft.route, draft.module, draft.last_error_code) if draft.include_context else None
    return CheckView(ok=not blocked and not needs_confirm, blocked=blocked, needs_confirm=needs_confirm, hits=hits,
                     text=out, length=len(out), context=ctx)
