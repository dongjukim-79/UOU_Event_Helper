"""이슈 초안·게이트·관리자 답 게이트(docs/stage7-design.md 3-3-6·3-3-7·5-3, S12·S14, 질문 39·41).

앱은 GitHub에 쓰지 않는다. 채택한 요청(또는 묶음)마다 제목·본문·라벨 **초안**을 짓고, 게이트를 지난 것만
[본문 복사]·[초안 파일 저장]·[gh 명령 복사]를 허락한다. 게이트는 초안을 지을 때와 복사·저장 직전 두 번 돈다.

[gh 명령 복사]에는 **고정 문자열 + 파일 경로만** 들어간다 — 제목은 동료 원문에서 AI가 만든 글이라 명령줄에 넣으면 관리자
셸 주입 통로가 된다. 제목·본문은 다운로드 폴더의 `fr-<id>-title.txt`·`fr-<id>-body.md`에 쓰고 명령은 그 경로를 읽는다:
- POSIX:      gh issue create -R '<owner/repo>' -t "$(cat '<title 파일>')" -F '<body 파일>' -l '<라벨>'
- PowerShell: gh issue create -R '<owner/repo>' -t (Get-Content -Raw '<title 파일>') -F '<body 파일>' -l '<라벨>'
라벨은 고정 목록(bug·enhancement·question)만, 저장소 이름은 `owner/repo` 형식 검사를 지난 값만 명령에 들어간다.

게이트(막음, 위치 표시): `privacy.patterns` 형태 + 학번꼴 + 가림 기호 꼴 + 요청자 라벨 사전 + 동료 이름 사전 + 이 PC 명단
이름·행사명 사전 + `제N회` 꼴 + URL + 요청함 주소 + **원문 조각 대조**(공백 제외 연속 20자). 제목·라벨은 여기에 더해
제어문자·줄바꿈·백틱·`$(`·`;`·`|`·`&`를 막는다. 관리자 답 게이트도 같은 함수를 쓰되, 그 요청 자신의 라벨·원문은 뺀다.
명단·동료 사전 밖의 일반 인명은 형태로 찾지 못한다 — 화면이 '사람 이름이 없는지 확인' 체크를 둔다(한계).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel

from app.contracts import FRGroup, FRInboxRecord
from app.feedback import textcheck as tc
from app.feedback.inbox import AnalysisEntry, ItemExtra
from app.privacy.patterns import CAR, CARD, EMAIL, PHONE, RRN

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
ISSUE_LABELS = ("bug", "enhancement", "question")
_KIND_LABEL = {"bug": "bug", "feature": "enhancement", "question": "question"}
_SHELL_RE = re.compile(r"[\x00-\x1f\x7f`;|&]|\$\(|[  ​-‏‪-‮⁦-⁩]")
_ID_SAFE_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_PATH_BAD_RE = re.compile(r"['\x00-\x1f\x7f`$\"]")
TITLE_MAX = 80
_SHAPES = {RRN: "주민번호", CARD: "카드번호", EMAIL: "메일 주소", PHONE: "전화번호", CAR: "차량번호"}
FOOTER = "<!-- 행사도우미 요청함이 지은 초안. 사람이 검토 후 올림 -->"


class GateFailed(Exception):
    def __init__(self, hits: list[tc.Hit], message: str = "게이트에 걸린 곳이 있어 막았습니다. 표시된 곳을 고치세요."):
        super().__init__(message)
        self.hits = hits
        self.message = message


@dataclass
class GateContext:
    labels: set[str] = field(default_factory=set)            # 요청자 라벨 전부(c01·admin …)
    colleague_names: list[str] = field(default_factory=list)  # colleagues.json 이름
    pc_names: list[str] = field(default_factory=list)         # 이 PC 행사 명단 이름
    event_titles: list[str] = field(default_factory=list)     # 이 PC 행사 이름
    originals: dict[str, str] = field(default_factory=dict)   # fr_id → 원문
    inbox_urls: list[str] = field(default_factory=list)       # 요청함 주소(관리자·동료 설정)


def scan(text: str, ctx: GateContext, *, field_name: str = "body", own_fr_id: str | None = None,
         own_label: str | None = None) -> list[tc.Hit]:
    t = text or ""
    hits: list[tc.Hit] = []

    def add(kind: str, s: int, e: int) -> None:
        hits.append(tc.hit(kind, "block", t, s, e, field=field_name))

    for kind, s, e in tc.shape_spans(t):
        add(_SHAPES.get(kind, kind), s, e)
    for s, e in tc.student_id_spans(t):
        add("학번꼴", s, e)
    for s, e in tc.mask_token_spans(t):
        add("가림 기호", s, e)
    for s, e in tc.invisible_spans(t):
        add("보이지 않는 문자", s, e)
    for s, e in tc.literal_spans(t, [lb for lb in ctx.labels if lb != own_label]):
        add("요청자 구분 번호", s, e)
    for s, e in tc.dict_spans(t, ctx.colleague_names):
        add("동료 이름", s, e)
    for s, e in tc.dict_spans(t, ctx.pc_names):
        add("명단 이름", s, e)
    for s, e in tc.literal_spans(t, ctx.event_titles, min_len=4):
        add("행사명", s, e)
    for s, e in tc.round_event_spans(t):
        add("회차꼴 행사명", s, e)
    for s, e in tc.literal_spans(t, ctx.inbox_urls, min_len=8):
        add("요청함 주소", s, e)
    for s, e in tc.url_spans(t):
        add("주소(URL)", s, e)
    others = [o for k, o in ctx.originals.items() if k != own_fr_id and o]
    for s, e in tc.fragment_spans(t, others):
        add("요청 원문 조각", s, e)
    # 같은 자리가 여러 갈래로 걸리면 하나만
    seen: set[tuple[int, int, str]] = set()
    out = []
    for h in sorted(hits, key=lambda h: (h.start, h.end, h.kind)):
        k = (h.start, h.end, h.kind)
        if k not in seen:
            seen.add(k)
            out.append(h)
    return out


def scan_line(text: str, field_name: str) -> list[tc.Hit]:
    """제목·라벨: 제어문자·줄바꿈·백틱·`$(`·`;`·`|`·`&`(이중 장치 — 명령에는 원래 파일 경로만 들어간다)."""
    return [tc.hit("셸 메타문자·제어문자", "block", text, m.start(), m.end(), field=field_name)
            for m in _SHELL_RE.finditer(text or "")]


# ---- 관리자 답 게이트(S14) --------------------------------------------------------------------------------

def gate_reply(reply: str, rec: FRInboxRecord, ctx: GateContext) -> list[tc.Hit]:
    """다른 동료 라벨·다른 요청 원문 조각·개인정보 형태 금지. 그 요청 자신의 라벨·원문은 빼고 본다."""
    return scan(reply, ctx, field_name="reply", own_fr_id=rec.fr_id, own_label=rec.label)


# ---- 이슈 초안 ---------------------------------------------------------------------------------------------

class IssueDraft(BaseModel):
    id: str                       # 요청 fr_id 또는 묶음 id
    target: str                   # 'item' · 'group'
    title: str
    body: str
    label: str
    repo: str | None = None
    issue_no: int | None = None   # 이미 이슈 번호가 있으면 화면이 '이미 이슈 번호가 있음'을 보인다
    hits: list[tc.Hit]
    blocked: bool
    member_ids: list[str]


def _summary(fr_id: str, entries: dict[str, AnalysisEntry], extras: dict[str, ItemExtra]) -> str:
    ex = extras.get(fr_id)
    if ex and ex.summary_edit:
        return ex.summary_edit
    e = entries.get(fr_id)
    if e and e.state == "ok" and e.analysis:
        return e.analysis.summary
    return ""


def _label(kinds: list[str]) -> str:
    if "bug" in kinds:
        return "bug"
    if "feature" in kinds:
        return "enhancement"
    return "question" if "question" in kinds else "enhancement"


def build_body(title: str, summaries: list[str], modules: list[str], n: int, people: int, versions: list[str],
               ids: list[str]) -> str:
    lines = ["## 요약", title, "", "## 현상·요청(요약, 원문 아님)"]
    lines += [f"- {s}" for s in summaries] or ["- (요약 없음 — 관리자가 적으세요)"]
    lines += ["", "## 영향 모듈"] + ([f"- {m}" for m in modules] or ["- unknown"])
    ver = ", ".join(versions) if versions else "모름"
    lines += ["", "## 출처", f"- 요청 {n}건(요청자 {people}명) · 앱 판 {ver} · 요청 번호 " +
              ", ".join(f"FR-{i[:8]}" for i in ids), FOOTER]
    return "\n".join(lines) + "\n"


def draft(target: str, did: str, members: list[FRInboxRecord], *, entries: dict[str, AnalysisEntry],
          extras: dict[str, ItemExtra], group: FRGroup | None, repo: str | None, ctx: GateContext,
          title_override: str | None = None, body_override: str | None = None) -> IssueDraft:
    summaries = [s for s in (_summary(r.fr_id, entries, extras) for r in members) if s]
    kinds = []
    modules: list[str] = []
    for r in members:
        e = entries.get(r.fr_id)
        ak = e.analysis.kind if e and e.analysis else None
        kinds.append(ak if ak in ("bug", "feature", "question") else r.kind_user)
        m = e.analysis.module if e and e.analysis and e.analysis.module != "unknown" else r.module_hint
        if m and m not in modules:
            modules.append(m)
    if title_override is not None:
        title = title_override
    elif group is not None and group.title:
        title = group.title
    else:
        title = summaries[0] if summaries else "(제목 — 관리자가 적으세요)"
    title = title.strip()[:TITLE_MAX]
    versions = sorted({r.context.app_version for r in members if r.context and r.context.app_version})
    body = body_override if body_override is not None else build_body(
        title, summaries, modules, len(members), len({r.label for r in members}), versions, [r.fr_id for r in members])
    label = _label(kinds)
    issue_no = group.issue_no if group is not None else (extras.get(did).issue_no if extras.get(did) else None)
    hits = gate_draft(title, body, label, repo, ctx, member_ids=[r.fr_id for r in members])
    return IssueDraft(id=did, target=target, title=title, body=body, label=label, repo=repo, issue_no=issue_no,
                      hits=hits, blocked=bool(hits), member_ids=[r.fr_id for r in members])


def gate_draft(title: str, body: str, label: str, repo: str | None, ctx: GateContext, *,
               member_ids: list[str] | None = None) -> list[tc.Hit]:
    """이슈 게이트(S12). 원문 조각은 **모든** 요청 원문과 대조한다(그 묶음 원문 포함)."""
    hits = scan(title, ctx, field_name="title") + scan_line(title, "title")
    hits += scan(body, ctx, field_name="body")
    if label not in ISSUE_LABELS:
        hits.append(tc.Hit(kind="라벨", level="block", start=0, end=len(label), excerpt=label[:20], field="label"))
    hits += scan_line(label, "label")
    if repo is not None and not REPO_RE.fullmatch(repo):
        hits.append(tc.Hit(kind="저장소 이름", level="block", start=0, end=len(repo), excerpt="", field="repo"))
    return hits


# ---- 파일·명령 -------------------------------------------------------------------------------------------

class SavedFiles(BaseModel):
    title_path: str
    body_path: str
    commands: dict[str, str]      # posix·powershell·web(브라우저 작성 화면) — 고정 문자열 + 파일 경로만


def _q(path: str) -> str:
    if _PATH_BAD_RE.search(path):
        raise ValueError("다운로드 폴더 경로에 명령에 넣을 수 없는 글자가 있습니다.")
    return "'" + path + "'"


def commands(repo: str, label: str, title_path: Path, body_path: Path) -> dict[str, str]:
    if not REPO_RE.fullmatch(repo or ""):
        raise ValueError("저장소 이름(owner/repo) 형식이 아닙니다.")
    if label not in ISSUE_LABELS:
        raise ValueError("이슈 라벨이 목록 밖입니다.")
    r, lb, t, b = _q(repo), _q(label), _q(str(title_path)), _q(str(body_path))
    posix = f'gh issue create -R {r} -t "$(cat {t})" -F {b} -l {lb}'
    return {"posix": posix, "powershell": f"gh issue create -R {r} -t (Get-Content -Raw {t}) -F {b} -l {lb}",
            "web": posix + " --web"}


def save_files(d: IssueDraft, out_dir: Path) -> SavedFiles:
    if d.blocked:
        raise GateFailed(d.hits)
    if not _ID_SAFE_RE.fullmatch(d.id):
        raise ValueError("초안 번호 형식이 아닙니다.")
    if not d.repo:
        raise ValueError("이슈를 올릴 저장소(owner/repo)를 요청함 설정에 먼저 넣으세요.")
    out_dir.mkdir(parents=True, exist_ok=True)
    tp = out_dir / f"fr-{d.id}-title.txt"
    bp = out_dir / f"fr-{d.id}-body.md"
    cmds = commands(d.repo, d.label, tp, bp)      # 경로 검사 먼저(쓰기 전에)
    tp.write_text(d.title, encoding="utf-8")
    bp.write_text(d.body, encoding="utf-8")
    return SavedFiles(title_path=str(tp), body_path=str(bp), commands=cmds)


def label_for_kind(kind: str) -> str:
    return _KIND_LABEL.get(kind, "enhancement")
