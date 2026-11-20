"""커밋 전 개인정보 형태 검사 훅(scripts/pii_precommit.py, .githooks/pre-commit) 시험.

이 파일도 같은 훅의 검사를 받으므로, 걸려야 하는 값은 조각을 이어 붙여 실행 중에만 만든다.
값은 모두 지어낸 것이다(실제 번호·차량·학번 아님).
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "pii_precommit.py"
HOOK = REPO / ".githooks" / "pre-commit"

_spec = importlib.util.spec_from_file_location("pii_precommit", SCRIPT)
pii = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(pii)

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git 없음")


def j(*parts: str) -> str:
    return "".join(parts)


# 걸려야 하는 지어낸 값(자리표시 꼴이 아닌 것)
MOBILE = j("010-", "48", "27-", "19", "35")
MOBILE_BARE = j("010", "4827", "1935")
LANDLINE = j("052-", "73", "1-", "48", "26")
INTL = j("+82 ", "10-", "4827-", "1935")
RRN_SEP = j("85", "0312", "-", "1", "748261")
CAR = j("38", "다", "71", "45")
CAR_ONE = j("7", "가", "38", "16")
CAR_REGION = j("서울", "38", "다", "7145")
STUDENT = j("2023", "4817")
KEY = j("sk-", "ant-", "aB3dE5gH7jK9mN1pQ3sT5vX7zA")
EMAIL_REAL = j("someone", "@", "ulsan.ac.kr")


def kinds(line: str, path: str = "backend/app/x.py") -> list[str]:
    return [k for k, _ in pii.scan_line(path, line)]


# ---- 형태 찾기 -------------------------------------------------------------------

@pytest.mark.parametrize("text,kind", [
    (f"연락처 {MOBILE}", "전화"),
    (f"연락처 {MOBILE_BARE}", "전화"),
    (f"사무실 {LANDLINE}", "전화"),
    (f"국제 {INTL}", "전화"),
    (f"주민 {RRN_SEP}", "주민번호"),
    (f"차량 {CAR}", "차량번호"),
    (f"차량 {CAR_ONE}", "차량번호"),        # 앞 숫자 1자리
    (f"차량 {CAR_REGION}", "차량번호"),     # 지역명 붙은 옛 형식
    (f"학번: {STUDENT}", "학번"),
    (f"student_id = {STUDENT}", "학번"),
    (f'API_KEY = "{KEY}"', "키"),
    (j("-----BEGIN ", "RSA PRIVATE KEY-----"), "키"),
    (f"메일 {EMAIL_REAL}", "이메일"),
])
def test_detects_each_kind(text, kind):
    assert kind in kinds(text)


def test_rrn_without_separator_needs_valid_check_digit():
    # 생년월일·성별·검증 숫자가 맞는 13자리만 주민번호로 본다
    body = j("850312", "174826")
    w = [2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5]
    check = (11 - sum(int(a) * b for a, b in zip(body, w)) % 11) % 10
    assert "주민번호" in kinds(f"번호 {body}{check}")
    assert "주민번호" not in kinds(f"번호 {body}{(check + 1) % 10}")
    assert kinds("주문번호 1234567890123") == []          # 날짜 꼴 아님


@pytest.mark.parametrize("text", [
    "행사일 2026. 11. 15. 오후 2시",
    "11월2026 예정",                    # 번호판에 없는 글자(월)
    "제3장 2026년 계획",
    "버전 20261116 빌드",                # 맥락 낱말 없음
    "학번 칸 기준일 20261116",            # 학번 맥락이 있어도 날짜 꼴 8자리는 제외
    "id = 123456789",                   # 맥락 낱말 없음
    "sha 1a2b3c4d5e6f",
    "x = 0.0521234567",                 # 소수
    "2026-11-16 회의",
])
def test_no_false_positive_on_ordinary_text(text):
    assert kinds(text) == []


# ---- 허용 목록 ---------------------------------------------------------------------

def test_fixture_phone_allowed_under_tests_fixtures():
    line = j("연락처 010-", "0000-", "4821")
    assert kinds(line, "backend/tests/fixtures/roster.csv") == []


@pytest.mark.parametrize("value", [
    j("010-", "0000-", "0000"),         # 국번 0000(배정되지 않는 번호)
    j("052-", "000-", "1234"),
    j("(052) ", "000-", "0000"),
    j("010-", "1111-", "2222"),         # 한 숫자 반복
    j("010", "1234", "5678"),           # 1씩 오름
    j("052-", "259-", "0000"),          # 일반전화 가입자번호 0000(대표번호 꼴)
    j("12", "가", "3456"),               # 1씩 오르는 차량번호
    j("123", "나", "4567"),
    j("900101-", "1234567"),            # 뒷자리 1234567
    j("가상01 ", "test", "@", "example.com"),
    j("a", "@", "example.ac.kr"),
    j("noreply", "@", "anthropic.com"),
])
def test_placeholder_values_allowed_anywhere(value):
    assert kinds(value) == []


def test_mobile_with_zero_subscriber_still_blocked():
    # 휴대전화 끝 0000은 개인 번호일 수 있어 일반전화 규칙과 달리 막는다
    assert "전화" in kinds(j("010-", "4827-", "0000"))


def test_student_context_from_csv_header():
    lines = [(1, "이름,학번,소속"), (2, f"가상01,{STUDENT},기계공학부")]
    found = pii.scan_lines("backend/tests/fixtures/roster.csv", lines)
    assert [(n, k) for _, n, k, _ in found] == [(2, "학번")]
    # 같은 숫자라도 표 파일이 아니고 같은 줄에 맥락이 없으면 걸지 않는다
    assert pii.scan_lines("notes.md", lines[1:]) == []


def test_binary_extension_skipped():
    assert pii.scan_lines("a.png", [(1, f"연락처 {MOBILE}")]) == []


def test_mask_hides_value():
    masked = pii._mask(MOBILE)
    assert MOBILE not in masked and masked.startswith("010")


# ---- git으로 직접 실행 -------------------------------------------------------------

@pytest.fixture
def repo(tmp_path):
    """사용자 git 설정과 분리된 임시 저장소. 훅 스크립트를 같은 자리에 복사한다."""
    root = tmp_path / "저장소 사본"          # 공백·한글 경로
    (root / "scripts").mkdir(parents=True)
    (root / ".githooks").mkdir()
    shutil.copy2(SCRIPT, root / "scripts" / "pii_precommit.py")
    shutil.copy2(HOOK, root / ".githooks" / "pre-commit")
    os.chmod(root / ".githooks" / "pre-commit", 0o755)
    empty = tmp_path / "gitconfig"
    empty.write_text("")
    env = dict(os.environ, GIT_CONFIG_GLOBAL=str(empty), GIT_CONFIG_NOSYSTEM="1",
               GIT_AUTHOR_NAME="가상01", GIT_AUTHOR_EMAIL="a@example.com",
               GIT_COMMITTER_NAME="가상01", GIT_COMMITTER_EMAIL="a@example.com")

    def git(*args, check=True):
        return subprocess.run(["git", *args], cwd=root, env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", check=check)

    def run_script(*args):
        return subprocess.run([sys.executable, str(root / "scripts" / "pii_precommit.py"), *args],
                              cwd=root, env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")

    git("init", "-q")
    git("config", "commit.gpgsign", "false")
    return root, git, run_script


def _write(root: Path, rel: str, text: str, encoding: str = "utf-8") -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode(encoding))


@needs_git
def test_staged_phone_blocks_commit_and_hides_value(repo):
    root, git, run = repo
    _write(root, "notes/연락.md", f"담당 {MOBILE}\n")
    git("add", "-A")
    r = run()
    assert r.returncode == 1
    assert "notes/연락.md:1: 전화" in r.stderr
    assert MOBILE not in r.stderr and MOBILE not in r.stdout
    assert "--no-verify" in r.stderr


@needs_git
def test_clean_and_fixture_changes_pass(repo):
    root, git, run = repo
    _write(root, "backend/tests/fixtures/roster.csv",
           j("이름,연락처,메일\n", "가상01,010-0000-", "4821,가상01@example.com\n"))
    _write(root, "README.md", "행사도우미 2026. 11. 15.\n")
    git("add", "-A")
    assert run().returncode == 0


@needs_git
def test_only_added_lines_are_checked(repo):
    root, git, run = repo
    _write(root, "old.md", f"옛 줄 {CAR}\n둘째 줄\n")
    git("add", "-A")
    git("commit", "-q", "--no-verify", "-m", "옛 내용")
    _write(root, "old.md", f"옛 줄 {CAR}\n둘째 줄 고침\n")
    git("add", "-A")
    assert run().returncode == 0
    _write(root, "old.md", f"옛 줄 {CAR}\n둘째 줄 고침\n셋째 {RRN_SEP}\n")
    git("add", "-A")
    r = run()
    assert r.returncode == 1 and "old.md:3: 주민번호" in r.stderr and "old.md:1" not in r.stderr


@needs_git
def test_cp949_csv_with_student_header(repo):
    root, git, run = repo
    _write(root, "data/명단.csv", f"이름,학번\n가상01,{STUDENT}\n", encoding="cp949")
    git("add", "-A")
    r = run()
    assert r.returncode == 1 and "data/명단.csv:2: 학번" in r.stderr


@needs_git
def test_deleted_and_binary_files_ignored(repo):
    root, git, run = repo
    _write(root, "gone.md", "내용\n")
    git("add", "-A")
    git("commit", "-q", "--no-verify", "-m", "x")
    (root / "gone.md").unlink()
    (root / "img.bin").write_bytes(b"\x00\x01" + MOBILE.encode())
    git("add", "-A")
    assert run().returncode == 0


@needs_git
def test_paths_and_all_modes(repo):
    root, git, run = repo
    _write(root, "a.md", f"키 {KEY}\n")
    r = run(str(root / "a.md"))
    assert r.returncode == 1 and "키" in r.stderr and KEY not in r.stderr
    git("add", "-A")
    git("commit", "-q", "--no-verify", "-m", "x")
    assert run("--all").returncode == 1


@needs_git
@pytest.mark.skipif(shutil.which("sh") is None and os.name != "nt", reason="sh 없음")
def test_hook_via_core_hooks_path_and_no_verify(repo):
    """core.hooksPath로 연결한 훅이 커밋을 막고, --no-verify로만 건너뛴다(임시 저장소에서만 설정)."""
    root, git, _ = repo
    git("config", "core.hooksPath", ".githooks")
    _write(root, "a.md", f"차량 {CAR}\n")
    git("add", "-A")
    r = git("commit", "-q", "-m", "막혀야 함", check=False)
    assert r.returncode != 0
    assert "개인정보 형태 검사" in r.stderr and "--no-verify" in r.stderr
    assert git("rev-parse", "--verify", "HEAD", check=False).returncode != 0   # 커밋 안 됨
    r = git("commit", "-q", "--no-verify", "-m", "건너뜀", check=False)
    assert r.returncode == 0


@needs_git
def test_repository_has_no_findings():
    """저장소에 올라간 파일 전체에 거짓 양성이 없다(규칙을 바꾸면 여기서 먼저 드러난다)."""
    if not (REPO / ".git").exists():
        pytest.skip("저장소 사본이 아님")
    r = subprocess.run([sys.executable, str(SCRIPT), "--all"], cwd=REPO, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr


def test_install_scripts_set_hooks_path():
    sh = (REPO / "scripts" / "install.sh").read_text(encoding="utf-8")
    ps = (REPO / "scripts" / "install.ps1").read_text(encoding="utf-8-sig")
    assert "core.hooksPath .githooks" in sh
    assert "core.hooksPath .githooks" in ps
