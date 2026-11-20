"""주차 래퍼(parking-run.mjs) 통합 시험 — 가짜 엔진으로(docs/stage3-design.md 9장 '주차 래퍼').

실제 nicepark에 접속하지 않는다. 가짜 엔진(tests/fixtures/parking/fake-engine.mjs)을 공백·한글이 든 임시 폴더에
'<root>/automation/nicepark.js'로 복사하고, 옆에 가짜 playwright 패키지를 둔다. 차량번호는 모두 지어낸 자리표시 값.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from app.parking import engine

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "parking"
NODE = shutil.which("node")
pytestmark = [pytest.mark.parking,
              pytest.mark.skipif(NODE is None, reason="node가 없어 주차 래퍼 시험을 건너뜀")]

# 번호판 꼴(앞 숫자 1~3자리, 지역명 붙은 옛 꼴 포함) — 래퍼 출력에 하나도 없어야 한다
PLATE_SHAPES = re.compile(r"\d{1,3}\s?[가-힣]\s?\d{4}|[가-힣]{2}\s?\d{1,2}\s?[가-힣]\s?\d{4}")


def make_engine(base: Path, *, electron: bool = False) -> Path:
    """가짜 엔진 폴더(엔진 루트)를 만든다. electron이면 '<base>/resources/app' 꼴로."""
    root = base / "resources" / "app" if electron else base / "주차 엔진 폴더"
    (root / "automation").mkdir(parents=True)
    shutil.copy(FIXTURES / "fake-engine.mjs", root / "automation" / "nicepark.js")
    pw = root / "node_modules" / "playwright"
    pw.mkdir(parents=True)
    shutil.copy(FIXTURES / "fake-playwright.cjs", pw / "index.js")
    (pw / "package.json").write_text(json.dumps({"name": "playwright", "version": "9.9.9-fake", "main": "index.js"}),
                                     encoding="utf-8")
    (root / "package.json").write_text(json.dumps({"name": "fake-parking", "version": "1.1.1-fake", "type": "module"}),
                                       encoding="utf-8")
    (root / "data").mkdir()
    (root / "data" / "registered.json").write_text("{}\n", encoding="utf-8")   # 런처 전역 기록(건드리면 안 됨)
    return root


def fake_chromium(dir_: Path) -> Path:
    exe = dir_ / "chromium-fake" / "chrome"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text("", encoding="utf-8")
    return exe


@pytest.fixture
def eng(tmp_path: Path) -> Path:
    return make_engine(tmp_path)


def env_for(root: Path, tmp: Path, *, journal: Path | None = None, **extra: str) -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PLAYWRIGHT_BROWSERS_PATH", None)
    env.update({"PARKING_ENGINE": str(root / "automation" / "nicepark.js"),
                "PARKING_DATA_DIR": str(tmp / "앱 데이터")})
    if journal is not None:
        env["PARKING_JOURNAL"] = str(journal)
    env.update(extra)
    return env


def run(root: Path, tmp: Path, payload: dict, *, journal: Path | None = None, timeout: float = 30,
        **extra: str) -> tuple[int, list[dict], str]:
    r = subprocess.run([NODE, str(engine.WRAPPER)], input=(json.dumps(payload, ensure_ascii=False) + "\n").encode(),
                       capture_output=True, timeout=timeout, env=env_for(root, tmp, journal=journal, **extra))
    # 실제 백엔드처럼 stdin을 바로 닫으면 run은 취소로 본다 — 끝까지 돌려야 하는 시험은 run_open을 쓴다
    return r.returncode, engine.parse_lines(r.stdout), r.stdout.decode("utf-8")


def run_open(root: Path, tmp: Path, payload: dict, *, journal: Path | None = None, cancel_after: int | None = None,
             timeout: float = 30, **extra: str) -> tuple[int, list[dict], str]:
    """stdin을 열어 둔 채 돌린다(백엔드와 같은 방식). cancel_after개의 result 뒤에 cancel 줄을 보낸다."""
    p = subprocess.Popen([NODE, str(engine.WRAPPER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, env=env_for(root, tmp, journal=journal, **extra))
    assert p.stdin and p.stdout
    p.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode())
    p.stdin.flush()
    raw = b""
    results = 0
    deadline = time.monotonic() + timeout
    while True:
        line = p.stdout.readline()
        if not line:
            break
        raw += line
        if b'"type":"result"' in line:
            results += 1
            if cancel_after is not None and results == cancel_after:
                p.stdin.write(b'{"type":"cancel"}\n')
                p.stdin.flush()
        assert time.monotonic() < deadline, "래퍼가 끝나지 않음"
    code = p.wait(timeout=10)
    try:
        p.stdin.close()
    except OSError:
        pass
    return code, engine.parse_lines(raw), raw.decode("utf-8")


def of(events: list[dict], kind: str) -> list[dict]:
    return [e for e in events if e["type"] == kind]


RUN = {"mode": "run", "discount": "1시간 무료", "baseUrl": "http://parking.invalid/", "headless": True,
       "credentials": {"id": "tester", "pw": "x"}}


def test_check_mode_finds_playwright_from_engine_dir(eng, tmp_path):
    # 래퍼 폴더(backend/app/parking)에는 playwright가 없다 — 엔진 위치 기준으로 풀어야 한다
    assert not (engine.WRAPPER.parent / "node_modules").exists()
    code, ev, _ = run(eng, tmp_path, {"mode": "check"})
    assert code == 0
    hello, chk = of(ev, "hello")[0], of(ev, "check")[0]
    assert hello["seq"] == 0 and hello["playwright"] == "9.9.9-fake" and hello["engine_version"] == "1.1.1-fake"
    assert hello["engine_sha256"] == hashlib.sha256((eng / "automation" / "nicepark.js").read_bytes()).hexdigest()
    assert hello["node"].startswith("v")
    assert chk["exports"] == sorted(engine.EXPECTED_EXPORTS)
    assert chk["discounts"] == ["1시간 무료", "10시간 유료"]
    assert chk["chromium"] is False and chk["session"] is False
    fake_chromium(eng / ".fake-cache")
    (tmp_path / "앱 데이터").mkdir()
    (tmp_path / "앱 데이터" / "auth.json").write_text("{}", encoding="utf-8")
    _, ev, _ = run(eng, tmp_path, {"mode": "check"})
    chk = of(ev, "check")[0]
    assert chk["chromium"] is True and chk["session"] is True


def test_check_mode_uses_browsers_path_env(eng, tmp_path):
    pw = tmp_path / "pw-browsers"
    fake_chromium(pw)
    _, ev, _ = run(eng, tmp_path, {"mode": "check"}, PLAYWRIGHT_BROWSERS_PATH=str(pw))
    assert of(ev, "check")[0]["chromium"] is True


def test_run_results_by_index_journal_first_and_masked(eng, tmp_path):
    journal = tmp_path / "저널.jsonl"
    journal.write_text(json.dumps({"type": "map"}) + "\n", encoding="utf-8")
    plates = ["12가3456", "34나0000", "56다1111", "7라2222"]
    code, ev, raw = run_open(eng, tmp_path, {**RUN, "plates": plates}, journal=journal)
    assert code == 0
    res = of(ev, "result")
    assert [(r["index"], r["status"]) for r in res] == [(0, "success"), (1, "notfound"), (2, "ambiguous"), (3, "fail")]
    assert all(r["total"] == 4 for r in res)
    assert of(ev, "report")[0]["success"] == 1 and of(ev, "error") == []
    # seq가 0부터 하나씩 는다
    assert [e["seq"] for e in ev] == list(range(len(ev)))
    # 번호판 원문·꼴(제3자 번호판, 앞 숫자 1자리, 지역명 붙은 꼴)이 출력 어디에도 없다
    assert not PLATE_SHAPES.search(raw), raw
    assert "[차량]" in res[2]["reason"]
    # 저널: 백엔드의 첫 줄 뒤에 result 줄이 같은 내용으로(번호판 없이)
    lines = [json.loads(x) for x in journal.read_text(encoding="utf-8").splitlines()]
    assert lines[0] == {"type": "map"}
    assert [(x["index"], x["status"], x["reason"]) for x in lines[1:] if x["type"] == "result"] == \
        [(r["index"], r["status"], r["reason"]) for r in res]
    # 끝 표시(차량 경계에서 정상 종료)
    assert lines[-1]["type"] == "end" and lines[-1]["boundary"] is True and lines[-1]["code"] == "ok"
    assert not PLATE_SHAPES.search(journal.read_text(encoding="utf-8"))
    # 세션 파일은 PARKING_DATA_DIR에, 런처 data/는 그대로
    assert (tmp_path / "앱 데이터" / "auth.json").is_file()
    assert (eng / "data" / "registered.json").read_text(encoding="utf-8") == "{}\n"
    assert not (eng / "data" / "auth.json").exists()


@pytest.mark.parametrize("user,code,err", [
    ("timeout", 2, "login_timeout"),
    ("noform", 2, "login_failed"),
    ("nobrowser", 4, "browser_missing"),
])
def test_login_and_browser_errors(eng, tmp_path, user, code, err):
    rc, ev, raw = run_open(eng, tmp_path, {**RUN, "plates": ["12가3456"], "credentials": {"id": user, "pw": "x"}})
    assert rc == code
    assert of(ev, "error")[-1]["code"] == err and of(ev, "result") == []
    assert "x" not in [e.get("msg") for e in of(ev, "log")]   # 비밀번호가 로그로 나가지 않음


def test_login_timeout_message_points_to_site(eng, tmp_path):
    _, ev, _ = run_open(eng, tmp_path, {**RUN, "plates": ["12가3456"], "credentials": {"id": "timeout", "pw": "x"}})
    assert "비밀번호 만료" in of(ev, "error")[-1]["message"]


@pytest.mark.parametrize("payload", [
    {**RUN, "plates": ["서울12가3456"]},     # 정규화되지 않은 꼴
    {**RUN, "plates": []},
    {**RUN, "plates": ["12가3456"], "discount": "없는 할인"},
    {"mode": "nope"},
])
def test_bad_input(eng, tmp_path, payload):
    rc, ev, _ = run_open(eng, tmp_path, payload)
    assert rc == 3 and of(ev, "error")[-1]["code"] == "bad_input"


def test_missing_engine_is_bad_input(tmp_path):
    env = dict(os.environ, PARKING_ENGINE=str(tmp_path / "없음" / "nicepark.js"))
    r = subprocess.run([NODE, str(engine.WRAPPER)], input=b'{"mode":"check"}\n', capture_output=True, env=env, timeout=30)
    assert r.returncode == 3 and engine.parse_lines(r.stdout)[-1]["code"] == "bad_input"


def test_session_lost_after_two_timeout_fails(eng, tmp_path):
    rc, ev, raw = run_open(eng, tmp_path, {**RUN, "plates": ["12가3456", "34마0000", "56마1111", "78가2222"]})
    assert rc == 2
    assert [(r["index"], r["status"]) for r in of(ev, "result")] == [(0, "success"), (1, "fail"), (2, "fail")]
    assert of(ev, "error")[-1]["code"] == "session_lost"
    assert not PLATE_SHAPES.search(raw)


def test_cancel_at_on_result_boundary(eng, tmp_path):
    journal = tmp_path / "j.jsonl"
    plates = ["12바3456", "34바0000", "56바1111", "78바2222"]
    rc, ev, _ = run_open(eng, tmp_path, {**RUN, "plates": plates}, journal=journal, cancel_after=1,
                         FAKE_PARKING_DELAY_MS="300")
    assert rc == 130
    res = of(ev, "result")
    assert 1 <= len(res) < 4                      # 다음 경계에서 끝남
    assert ev[-1]["type"] == "error" and ev[-1]["code"] == "cancelled"
    jl = [json.loads(x) for x in journal.read_text(encoding="utf-8").splitlines()]
    assert jl[-1]["type"] == "end" and jl[-1]["code"] == "cancelled" and jl[-1]["boundary"] is True
    jl = [x for x in jl if x["type"] == "result"]
    assert [x["index"] for x in jl] == [r["index"] for r in res]   # 저널과 stdout이 같다
    assert len({r["index"] for r in res}) == len(res)             # 이중 기록 없음


def test_stdin_eof_counts_as_cancel_and_journal_survives(eng, tmp_path):
    journal = tmp_path / "j.jsonl"
    # subprocess.run은 설정 줄을 쓰고 stdin을 닫는다 = 백엔드가 죽은 것과 같다.
    # 가짜 엔진이 I/O 없이 한 번에 끝나면 EOF를 읽을 틈이 없으므로 실제처럼 차량마다 시간을 둔다.
    rc, ev, _ = run(eng, tmp_path, {**RUN, "plates": ["12바3456", "34바0000", "56바1111"]}, journal=journal,
                    FAKE_PARKING_DELAY_MS="200")
    assert rc == 130 and ev[-1]["code"] == "cancelled"
    jl = [json.loads(x) for x in journal.read_text(encoding="utf-8").splitlines()]
    assert jl[-1]["type"] == "end" and jl[-1]["boundary"] is True     # 경계에서 깨끗이 끝남(저널 맞추기가 check 안 붙임)
    assert len([x for x in jl if x["type"] == "result"]) == len(of(ev, "result")) >= 1


def test_last_line_survives_slow_reader(eng, tmp_path):
    """큰 출력 뒤 짧은 마지막 줄이 느린 읽는 쪽에서도 사라지지 않는다(write 콜백 뒤 종료)."""
    p = subprocess.Popen([NODE, str(engine.WRAPPER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL,
                         env=env_for(eng, tmp_path, FAKE_PARKING_NOISE="300"))
    assert p.stdin
    p.stdin.write((json.dumps({**RUN, "plates": ["12가3456", "34가0000"]}, ensure_ascii=False) + "\n").encode())
    p.stdin.write(b'{"type":"cancel"}\n')
    p.stdin.flush()
    time.sleep(1.0)                               # 읽지 않고 기다린다(파이프가 가득 참)
    out, _ = p.communicate(timeout=30)
    ev = engine.parse_lines(out)
    assert len(out) > 65536
    assert p.returncode == 130 and ev[-1]["type"] == "error" and ev[-1]["code"] == "cancelled"
    assert [e["seq"] for e in ev] == list(range(len(ev)))


def test_login_mode_saves_session_in_app_data(eng, tmp_path):
    rc, ev, _ = run_open(eng, tmp_path, {"mode": "login", "baseUrl": "http://parking.invalid/",
                                         "credentials": {"id": "tester", "pw": "x"}})
    assert rc == 0 and of(ev, "report")[0]["ok"] is True
    assert (tmp_path / "앱 데이터" / "auth.json").is_file()
    assert not (eng / "data" / "auth.json").exists()
    rc, ev, _ = run_open(eng, tmp_path, {"mode": "login", "baseUrl": "http://parking.invalid/",
                                         "credentials": {"id": "timeout", "pw": "x"}})
    assert rc == 2 and of(ev, "error")[-1]["code"] == "login_timeout"
    rc, ev, _ = run_open(eng, tmp_path, {"mode": "login", "baseUrl": "x"})
    assert rc == 3


def test_real_engine_shape_if_present():
    """실제 엔진은 import 경로·내보내기 이름만 읽어 확인한다(실행·접속하지 않음). 없으면 건너뜀."""
    real = Path.home() / "Dev" / "Web App" / "Parking" / "automation" / "nicepark.js"
    if not real.is_file():
        pytest.skip("이 PC에 주차 런처가 없음")
    src = real.read_text(encoding="utf-8")
    assert re.search(r"^import \{ chromium \} from 'playwright';", src, re.M)
    for name in engine.EXPECTED_EXPORTS:
        assert re.search(rf"^export (?:async )?(?:function|const) {name}\b", src, re.M), name
    assert "process.env.PARKING_DATA_DIR" in src
