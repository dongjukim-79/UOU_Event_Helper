#!/usr/bin/env python3
"""커밋 전 개인정보 형태 검사(decisions.md 4장, stage3-design.md 11-2의 2번).

스테이징된 변경의 **추가된 줄**에서 아래 형태를 찾으면 커밋을 막는다.
  - 전화: 휴대전화(010-…)·지역번호(052-…)·국제 표기(+82 …)
  - 주민번호: 6자리-7자리(뒷자리 첫 숫자 1~8), 구분자 없으면 생년월일·검증 숫자까지 맞을 때만
  - 차량번호: 앞 숫자 1~3자리 + 번호판 한글 한 글자 + 4자리(예: 12가3456, 서울12가3456)
  - 학번: 8~10자리 숫자. 같은 줄(또는 CSV·TSV 파일 안)에 '학번' 같은 말이 있을 때만
  - 키: sk-…·ghp_…·AKIA…·AIza…·개인 키 블록
  - 이메일: example.com 등 예시용 도메인이 아니면

허용 목록(설계가 정한 지어낸 형태 + 저장소 전체 검사에서 나온 거짓 양성을 줄이는 규칙):
  - `tests/fixtures/` 아래 파일의 `010-0000-xxxx` 휴대전화(설계 11-2)
  - 예시용 메일 도메인: example.com·example.org·example.net, 'example' 단을 품은 도메인
    (예: example.ac.kr), .example·.test·.invalid·.localhost
  - 이름(가상NN)은 형태로 찾지 않으므로 따로 허용할 것이 없다
  - 어디서나 '뻔한 자리표시 값'(`_placeholder`): 국번이 0으로만 된 전화(052-000-0000,
    010-0000-1111 — 배정되지 않는 번호), 숫자가 1씩 오르는 값(12가3456, 01012345678),
    국번·가입자번호가 각각 한 숫자 반복(010-1111-2222), 일반전화의 가입자번호 0000
    (기관 대표번호 꼴), 주민번호 뒷자리 1234567 꼴.
    기존 시험·코드·문서의 예시가 모두 이 꼴이라 `--all`에서 거짓 양성으로 나왔다.
  - 그 밖에 이 스크립트에 적힌 고정 허용 규칙(아래 `_SOURCE_ALLOW` 참고, 이유 함께 기록)

쓰는 법(파이썬 표준 라이브러리만 쓴다. 맥·윈도우 모두 동작):
  python scripts/pii_precommit.py            # 스테이징된 변경 검사(훅이 부르는 방식)
  python scripts/pii_precommit.py --all      # 저장소에 올라간 파일 전체 검사
  python scripts/pii_precommit.py 파일 ...    # 지정한 파일 전체 검사

찾은 값은 출력에 그대로 쓰지 않는다(앞 몇 글자만 남기고 가린다).
종료 코드: 0 깨끗함, 1 찾음, 2 실행 오류.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

# ---- 형태 ---------------------------------------------------------------------

PHONE, RRN, CAR, STUDENT, KEY, EMAIL = "전화", "주민번호", "차량번호", "학번", "키", "이메일"

# 번호판 가운데 글자(자가용·영업용·렌터카·택배·군용 등 실제로 쓰는 글자만).
# '월·일·년·장·항·쪽' 같은 글자를 빼서 '11월2026' 같은 날짜 글을 잡지 않는다.
_PLATE_HANGUL = (
    "가나다라마거너더러머버서어저고노도로모보소오조구누두루무부수우주"
    "아바사자배하허호육해공국합"
)

_PHONE_PATTERNS = [
    # 휴대전화: 010-0000-0000, 01000000000, 010.0000.0000, 010 0000 0000
    re.compile(r"(?<![\d.])01[016789][-. ]?\d{3,4}[-. ]?\d{4}(?![\d])"),
    # 국제 표기: +82-10-0000-0000, +82 52 000 0000
    re.compile(r"\+82[-. ]?(?:\(0\))?0?\d{1,2}[-. )]?\d{3,4}[-. ]?\d{4}(?!\d)"),
    # 지역번호(구분자 필수): 052-000-0000, (052) 000-0000, 02-000-0000
    re.compile(r"(?<![\d+.\-])(?:\(0\d{1,2}\)[ ]?|0\d{1,2}[-)][ ]?)\d{3,4}-\d{4}(?![\d\-])"),
]
_RRN_SEP = re.compile(r"(?<![\d\-])(\d{2})(\d{2})(\d{2})[- ]([1-8])\d{6}(?![\d\-])")
_RRN_BARE = re.compile(r"(?<!\d)\d{13}(?!\d)")
# 숫자·한글 사이 공백·하이픈 한 칸도 받는다('12가 3456'·'12 가 3456'·'12가-3456' 꼴 — 앱 정규화와 같은 범위)
_CAR = re.compile(r"(?<![\d\-])\d{1,3}[ ]?[" + _PLATE_HANGUL + r"][ \-]?\d{4}(?![\d\-])")
_STUDENT_NUM = re.compile(r"(?<![\d.\-])\d{8,10}(?![\d.\-])")
_STUDENT_CTX = re.compile(r"학번|학생번호|student[_ ]?(?:id|no|number)", re.I)
_KEY_PATTERNS = [
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}"),
    re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
]
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@([A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,})")

# ---- 허용 목록 -----------------------------------------------------------------

_FIXTURE_PHONE = re.compile(r"010[-. ]?0000[-. ]?\d{4}")
_EXAMPLE_DOMAINS = re.compile(
    r"(?:^|\.)(?:example\.[a-z0-9.\-]+|[a-z0-9\-]+\.(?:example|test|invalid|localhost))$", re.I
)

# 고정 허용 규칙: (경로 정규식, 종류, 값 정규식, 이유).
# 저장소 전체 검사(--all)에서 나온 거짓 양성만 여기에 더한다. 실제 개인정보는 넣지 않는다.
_SOURCE_ALLOW: list[tuple[re.Pattern[str], str, re.Pattern[str], str]] = [
    # 자동 발신 전용 주소(커밋 공동 저자 표기 등)는 사람의 연락처가 아니다.
    (re.compile(r".*"), EMAIL, re.compile(r"^no-?reply@", re.I), "자동 발신 전용 주소"),
    # 가림 시험이 학교 대표 국번(259) 꼴의 표기 변형을 다룬다. 가입자번호 0001은 자리표시 값.
    (re.compile(r"(?:^|/)backend/tests/test_pipeline\.py$"), PHONE, re.compile(r"259[-. ]?0001$"),
     "가림 시험의 표기 변형 표본(가입자번호 0001)"),
    # 한글 편집기 빌드본(rhwp-studio, MIT, scripts/build_rhwp_studio.sh가 만듦)은 외부 공개 산출물이다.
    # 압축된 JS·WASM 속 숫자 상수(019…)와 글꼴 라이선스 원문의 제작자 메일이 걸린다 — 우리 데이터가 아니다.
    (re.compile(r"(?:^|/)vendor/rhwp-studio/"), PHONE, re.compile(r".*"), "외부 편집기 빌드본의 숫자 상수"),
    (re.compile(r"(?:^|/)vendor/rhwp-studio/"), EMAIL, re.compile(r".*"), "외부 편집기 빌드본·글꼴 라이선스 원문"),
]

_TEXT_SKIP_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".hwp", ".hwpx", ".zip",
    ".woff", ".woff2", ".ttf", ".otf", ".docx", ".pptx",
}
# 명단 표 파일: 줄 단위 diff로는 볼 수 없어 파일 전체를 풀어 본다(.xlsx는 셀 글자, .xls는 풀 수 없어 막는다)
_XLSX_EXT = {".xlsx", ".xlsm"}
_XLS_EXT = {".xls"}
UNREADABLE = "검사 불가 명단 파일"


def _is_fixture(path: str) -> bool:
    p = "/" + path.replace("\\", "/")
    return "/tests/fixtures/" in p


def _rrn_bare_ok(digits: str) -> bool:
    """구분자 없는 13자리가 주민번호 꼴(생년월일·성별·검증 숫자)인지."""
    mm, dd, g = int(digits[2:4]), int(digits[4:6]), digits[6]
    if not (1 <= mm <= 12 and 1 <= dd <= 31 and g in "12345678"):
        return False
    w = [2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5]
    check = (11 - sum(int(a) * b for a, b in zip(digits[:12], w)) % 11) % 10
    return check == int(digits[12])


def _looks_like_date(num: str) -> bool:
    if len(num) != 8:
        return False
    y, m, d = int(num[:4]), int(num[4:6]), int(num[6:8])
    return 1900 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31


def _ascending(digits: str) -> bool:
    return len(digits) >= 6 and all(int(b) == (int(a) + 1) % 10 for a, b in zip(digits, digits[1:]))


def _repeated(group: str) -> bool:
    return bool(group) and len(set(group)) == 1


def _placeholder(kind: str, value: str) -> bool:
    """누가 봐도 지어낸 자리표시 값인지(배정되지 않는 국번, 1씩 오르는 숫자, 한 숫자 반복)."""
    digits = re.sub(r"\D", "", value)
    if kind == PHONE:
        groups = re.findall(r"\d+", value)
        if digits.startswith("82"):            # +82 국제 표기: 국가 번호를 떼고 본다
            digits = digits[2:]
            groups = groups[1:]
        if len(groups) == 1:                   # 구분자 없는 번호: 끝 4자리가 가입자번호
            g = groups[0]
            pre = 3 if g.startswith("01") else (2 if g.startswith("02") else 3)
            groups = [g[:pre], g[pre:-4], g[-4:]]
        if len(groups) < 3:
            return False
        mid, last = groups[-2], groups[-1]
        mobile = "".join(groups).lstrip("0").startswith("1")
        return (set(mid) == {"0"} or _ascending(mid + last)
                or (_repeated(mid) and _repeated(last))
                # 일반전화의 가입자번호 0000은 기관 대표번호 꼴(개인 번호가 아님)이거나 자리표시 값
                or (not mobile and set(last) == {"0"}))
    if kind == RRN:
        back = digits[6:]
        return back[1:] in ("234567", "000000") or _repeated(back[1:])
    if kind == CAR:
        # 1씩 오르는 값(12가3456)·뒤 4자리 한 숫자 반복(56다1111)은 시험·문서가 두루 쓰는 자리표시 값이다
        # (설계 11-2 구현 차이). 뒤 4자리가 같은 실제 번호판도 통과하는 것은 알고 둔 한계다
        return _ascending(digits) or _repeated(digits[-4:])
    if kind == STUDENT:
        return digits.startswith("12345")          # 12345xxx — 표본 명단의 지어낸 학번
    return False


def _allowed(path: str, kind: str, value: str) -> bool:
    if kind == PHONE and _is_fixture(path) and _FIXTURE_PHONE.fullmatch(value.strip()):
        return True
    if _placeholder(kind, value):
        return True
    if kind == EMAIL:
        domain = value.rsplit("@", 1)[-1]
        if _EXAMPLE_DOMAINS.search(domain):
            return True
    norm = path.replace("\\", "/")
    for path_re, k, val_re, _why in _SOURCE_ALLOW:
        if k == kind and path_re.search(norm) and val_re.search(value):
            return True
    return False


def scan_line(path: str, line: str, *, file_ctx: bool = False) -> list[tuple[str, str]]:
    """한 줄에서 (종류, 값) 목록을 찾는다. file_ctx: 파일에 학번 맥락이 있는 표 파일."""
    found: list[tuple[str, str]] = []
    taken: list[tuple[int, int]] = []

    def add(kind: str, m: re.Match[str]) -> None:
        s, e = m.span()
        if any(s < te and ts < e for ts, te in taken):
            return
        taken.append((s, e))
        if not _allowed(path, kind, m.group(0)):
            found.append((kind, m.group(0)))

    for pat in _KEY_PATTERNS:
        for m in pat.finditer(line):
            add(KEY, m)
    for m in _RRN_SEP.finditer(line):
        mm, dd = int(m.group(2)), int(m.group(3))
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            add(RRN, m)
    for m in _RRN_BARE.finditer(line):
        if _rrn_bare_ok(m.group(0)):
            add(RRN, m)
    for m in _EMAIL.finditer(line):
        add(EMAIL, m)
    for pat in _PHONE_PATTERNS:
        for m in pat.finditer(line):
            add(PHONE, m)
    for m in _CAR.finditer(line):
        add(CAR, m)
    if file_ctx or _STUDENT_CTX.search(line):
        for m in _STUDENT_NUM.finditer(line):
            if not _looks_like_date(m.group(0)):
                add(STUDENT, m)
    return found


def _table_ext(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in {".csv", ".tsv"}


def scan_lines(path: str, lines: list[tuple[int, str]], *, whole_text: str = "") -> list[tuple[str, int, str, str]]:
    """(경로, 줄 번호, 종류, 값) 목록. whole_text: 학번 맥락 판단용 파일 전체 내용."""
    if os.path.splitext(path)[1].lower() in _TEXT_SKIP_EXT:
        return []
    ctx_text = whole_text or "\n".join(t for _, t in lines)
    file_ctx = _table_ext(path) and bool(_STUDENT_CTX.search(ctx_text))
    out = []
    for no, text in lines:
        for kind, value in scan_line(path, text, file_ctx=file_ctx):
            out.append((path, no, kind, value))
    return out


# ---- git 입출력 ---------------------------------------------------------------

def _decode(raw: bytes) -> str | None:
    # UTF-16(엑셀 '유니코드 텍스트' 저장 = 앱이 읽는 .txt 명단) — BOM이 있거나 NUL이 한쪽 자리에만 몰려 있으면
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    if b"\x00" in raw:
        sample = raw[:4096]
        odd, even = sample[1::2].count(0), sample[0::2].count(0)
        if len(sample) >= 4 and max(odd, even) >= len(sample) // 4 and min(odd, even) == 0:
            try:
                return raw.decode("utf-16-le" if odd > even else "utf-16-be")
            except UnicodeDecodeError:
                pass
        return None   # 바이너리
    for enc in ("utf-8", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _xlsx_text(raw: bytes) -> str | None:
    """.xlsx 셀 글자를 '행마다 한 줄, 칸은 탭'으로 푼다(표준 라이브러리 zipfile만). 풀지 못하면 None.
    숫자 서식 칸이 앞 0을 뗀 휴대전화(10xxxxxxxx)는 0을 붙여 본다."""
    import html as _html
    import io
    import zipfile
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
    except (zipfile.BadZipFile, OSError):
        return None
    try:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            sx = z.read("xl/sharedStrings.xml").decode("utf-8", errors="replace")
            for si in re.findall(r"<si\b.*?</si>", sx, flags=re.S):
                shared.append(_html.unescape("".join(re.findall(r"<t\b[^>]*>(.*?)</t>", si, flags=re.S))))
        lines: list[str] = []
        for name in sorted(n for n in z.namelist() if re.match(r"xl/worksheets/[^/]+\.xml$", n)):
            sheet = z.read(name).decode("utf-8", errors="replace")
            for row in re.findall(r"<row\b.*?</row>", sheet, flags=re.S):
                cells = []
                for attrs, body in re.findall(r"<c\b([^>]*?)(?:/>|>(.*?)</c>)", row, flags=re.S):
                    t = re.search(r'\bt="([^"]+)"', attrs)
                    v = re.search(r"<v>(.*?)</v>", body or "", flags=re.S)
                    if t and t.group(1) == "s" and v:
                        try:
                            cells.append(shared[int(v.group(1))])
                        except (ValueError, IndexError):
                            cells.append("")
                    elif t and t.group(1) == "inlineStr":
                        cells.append(_html.unescape("".join(re.findall(r"<t\b[^>]*>(.*?)</t>", body or "", flags=re.S))))
                    elif v:
                        val = _html.unescape(v.group(1))
                        cells.append("0" + val if re.fullmatch(r"10\d{8}", val) else val)
                lines.append("\t".join(cells))
        return "\n".join(lines)
    except (KeyError, OSError, zipfile.BadZipFile, RuntimeError):
        return None


def scan_blob(path: str, raw: bytes) -> list[tuple[str, int, str, str]] | None:
    """줄 단위 diff로 볼 수 없는 파일(.xlsx·.xls·UTF-16 글)을 통째로 본다. 해당하지 않으면 None."""
    ext = os.path.splitext(path)[1].lower()
    if ext in _XLS_EXT:
        # 옛 엑셀 형식은 표준 라이브러리로 풀 수 없다 — 명단일 수 있으므로 막는다(앱도 .xls를 받지 않는다)
        return [(path, 1, UNREADABLE, ".xls")]
    if ext in _XLSX_EXT:
        text = _xlsx_text(raw)
        if text is None:
            return [(path, 1, UNREADABLE, ext)]
    elif raw[:2] in (b"\xff\xfe", b"\xfe\xff") or b"\x00" in raw[:4096]:
        text = _decode(raw)
        if text is None:
            return None            # 정말 바이너리(그림 등)
    else:
        return None
    lines = [(i, t.rstrip("\r")) for i, t in enumerate(text.split("\n"), 1)]
    fake = path if ext not in _XLSX_EXT else path + ".tsv"      # 표 파일로 보아 학번 맥락을 파일 단위로
    return [(path, no, kind, value) for _, no, kind, value in scan_lines(fake, lines, whole_text=text)]


def _git(args: list[str]) -> bytes:
    return subprocess.run(["git", *args], check=True, capture_output=True).stdout


_HUNK = re.compile(rb"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def staged_added_lines() -> dict[str, list[tuple[int, str]]]:
    """스테이징된 변경에서 파일별 (줄 번호, 추가된 줄)."""
    raw = _git(["-c", "core.quotepath=off", "diff", "--cached", "--no-color", "--no-ext-diff",
                "-U0", "--diff-filter=ACMR", "--text", "--src-prefix=a/", "--dst-prefix=b/"])
    files: dict[str, list[tuple[int, str]]] = {}
    cur: str | None = None
    lineno = 0
    for bline in raw.split(b"\n"):
        if bline.startswith(b"+++ "):
            target = bline[4:].rstrip(b"\r")
            cur = None
            if target != b"/dev/null":
                name = target.decode("utf-8", errors="replace")
                if name.startswith('"') and name.endswith('"'):
                    name = name[1:-1]
                cur = name[2:] if name.startswith("b/") else name
                files.setdefault(cur, [])
            continue
        m = _HUNK.match(bline)
        if m:
            lineno = int(m.group(1))
            continue
        if cur is None or bline.startswith(b"--- "):
            continue
        if bline.startswith(b"+"):
            text = _decode(bline[1:].rstrip(b"\r"))
            if text is not None:
                files[cur].append((lineno, text))
            lineno += 1
    return files


def _staged_bytes(path: str) -> bytes:
    try:
        return _git(["show", f":{path}"])
    except subprocess.CalledProcessError:
        return b""


def _staged_blob(path: str) -> str:
    return _decode(_staged_bytes(path)) or ""


def _read_bytes(path: str) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def _scan_file(path: str, rel: str) -> list[tuple[str, int, str, str]]:
    raw = _read_bytes(path)
    if raw is None:
        return []
    blob = scan_blob(rel, raw)
    if blob is not None:
        return blob
    got = _file_lines(path)
    return scan_lines(rel, got[0], whole_text=got[1]) if got else []


def _file_lines(path: str) -> tuple[list[tuple[int, str]], str] | None:
    raw = _read_bytes(path)
    if raw is None:
        return None
    text = _decode(raw)
    if text is None:
        return None
    return [(i, t.rstrip("\r")) for i, t in enumerate(text.split("\n"), 1)], text


def _mask(value: str) -> str:
    keep = 3 if len(value) > 6 else 1
    return value[:keep] + "*" * max(len(value) - keep, 3)


def report(findings: list[tuple[str, int, str, str]], *, staged: bool) -> None:
    out = sys.stderr
    print("[개인정보 형태 검사] 개인정보로 보이는 형태를 찾았습니다.", file=out)
    for path, no, kind, value in findings:
        print(f"  {path}:{no}: {kind} {_mask(value)}", file=out)
    print("", file=out)
    print("  시험 표본에는 지어낸 값만 씁니다(tests/fixtures/ 아래 010-0000-xxxx, "
          "example.com 메일, 가상NN 이름).", file=out)
    if staged:
        print("  지어낸 값이 확실한데 걸렸다면 값을 허용 형태로 바꾸거나, "
              "확인 뒤 한 번만 'git commit --no-verify'로 검사를 건너뛸 수 있습니다.", file=out)


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        for s in (sys.stdout, sys.stderr):
            try:
                s.reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001 - 콘솔 인코딩을 못 바꿔도 검사는 한다
                pass
    findings: list[tuple[str, int, str, str]] = []
    staged = False
    try:
        if argv[:1] == ["--all"]:
            names = _git(["-c", "core.quotepath=off", "ls-files", "-z"]).split(b"\x00")
            top = _git(["rev-parse", "--show-toplevel"]).decode().strip()
            for n in names:
                if not n:
                    continue
                rel = n.decode("utf-8", errors="replace")
                findings += _scan_file(os.path.join(top, rel), rel)
        elif argv:
            for p in argv:
                findings += _scan_file(p, p)
        else:
            staged = True
            for path, lines in staged_added_lines().items():
                ext = os.path.splitext(path)[1].lower()
                if ext in _XLSX_EXT or ext in _XLS_EXT or not lines:
                    # 엑셀·UTF-16 글은 줄 단위 diff가 깨지므로 스테이징된 파일 전체를 본다
                    blob = scan_blob(path, _staged_bytes(path))
                    if blob is not None:
                        findings += blob
                        continue
                if not lines:
                    continue
                whole = _staged_blob(path) if _table_ext(path) else ""
                findings += scan_lines(path, lines, whole_text=whole)
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        print(f"[개인정보 형태 검사] git 실행 실패: {e}", file=sys.stderr)
        return 2
    if findings:
        report(findings, staged=staged)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
