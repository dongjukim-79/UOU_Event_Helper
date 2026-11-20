"""주차 엔진 찾기·래퍼 띄우기·점검(docs/stage3-design.md 4-1·4-2·4-6·4-7).

엔진(<engine_dir>/automation/nicepark.js)은 이 저장소에 넣지 않고 고치지 않는다. 래퍼 `parking-run.mjs`만
하위 프로세스로 띄운다. 셸을 쓰지 않고 인자 배열로 띄워 공백·한글 경로를 그대로 넘긴다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import platformdirs

from app import secrets as secret_store
from app.contracts import ParkingCheck, Settings
from app.exporter.kordoc import find_node, node_major, node_version

WRAPPER = Path(__file__).resolve().parent / "parking-run.mjs"
ENGINE_REL = Path("automation") / "nicepark.js"
APP_NAME = "UOU_Event_Helper"
ENV_DATA_DIR = "UOU_EVENT_HELPER_PARKING_DATA_DIR"   # 시험·특수 설치용 세션 폴더 덮어쓰기

# 검증한 엔진 nicepark.js의 sha256(앞 16자로 비교). 다르면 경고만 한다(질문 23).
VERIFIED_ENGINE_SHA256: frozenset[str] = frozenset({
    "656aaa147c62a244",   # Parking v1.1.1, 2026-07-09 수정본(4-1)
})
EXPECTED_EXPORTS = ("DISCOUNTS", "clearSession", "hasSession", "last4", "loginAndSaveSession",
                    "runRegistration")
NODE_MIN_MAJOR = 18                   # playwright engines.node >=18
CHECK_TIMEOUT_S = 30.0

# 래퍼 종료 코드(4-2)
EXIT_OK, EXIT_OTHER, EXIT_LOGIN, EXIT_INPUT, EXIT_BROWSER, EXIT_CANCELLED = 0, 1, 2, 3, 4, 130

# 래퍼 error.code → 화면 문구(래퍼 메시지가 비었을 때)
ERROR_TEXT = {
    "login_failed": "주차 사이트에 로그인하지 못했습니다. 설정 > 주차에서 세션을 다시 만드세요.",
    "login_timeout": "로그인 확인 시간이 지났습니다. 비밀번호 만료·오류일 수 있습니다. nicepark 사이트에 직접 로그인해 확인하세요.",
    "session_lost": "주차 세션이 끊겼습니다. 설정 > 주차에서 세션을 다시 만든 뒤 [이어서 실행]하세요.",
    "browser_missing": "주차 엔진용 브라우저(Chromium)를 찾지 못했습니다.",
    "bad_input": "주차 엔진에 넘긴 값이 올바르지 않습니다.",
    "cancelled": "등록을 중지했습니다.",
    "internal": "주차 엔진 실행 중 오류가 났습니다.",
}


class EngineMissing(Exception):
    """엔진·node가 없어 실행할 수 없다(422 'engine'). 한국어 메시지."""


def data_dir() -> Path:
    """세션 파일(auth.json)을 두는 앱 데이터 폴더. 행사 폴더·런처 data/와 분리한다(질문 21)."""
    env = os.environ.get(ENV_DATA_DIR)
    if env:
        return Path(env).expanduser()
    return Path(platformdirs.user_data_dir(APP_NAME, appauthor=False)) / "parking"


RUNNING_FILE = "wrapper_running.json"   # 돌고 있는 래퍼 표시(pid·실행 id) — 앱이 죽어도 남는다


def running_path() -> Path:
    return data_dir() / RUNNING_FILE


def pid_alive(pid: int | None) -> bool:
    """프로세스가 살아 있는가. 윈도우에서 os.kill(pid, 0)은 프로세스를 끝내므로 쓰지 않는다."""
    if not pid or pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.windll.kernel32   # type: ignore[attr-defined]
        h = k32.OpenProcess(0x1000, False, int(pid))    # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
            return bool(ok) and code.value == 259         # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def mark_running(pid: int, run_id: str | None) -> None:
    """래퍼를 띄운 직후 적는다. 앱이 갑자기 끝나도 다음 앱이 '아직 도는 래퍼'를 알아보게(4-5)."""
    path = running_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".part")
        tmp.write_text(json.dumps({"pid": int(pid), "run_id": run_id}), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def clear_running(pid: int | None) -> None:
    """래퍼가 끝나면 지운다(다른 래퍼의 표시면 두기)."""
    path = running_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(data, dict) and data.get("pid") == pid:
        try:
            path.unlink()
        except OSError:
            pass


def orphan_running(own_pids: set[int] | frozenset[int] = frozenset()) -> dict | None:
    """앞선 앱이 남긴(이 앱이 띄우지 않은) 살아 있는 래퍼 {pid, run_id}. 죽었으면 표시를 지우고 None."""
    path = running_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("pid"), int):
        return None
    if data["pid"] in own_pids:
        return None
    if not pid_alive(data["pid"]):
        try:
            path.unlink()
        except OSError:
            pass
        return None
    return data


def session_path() -> Path:
    """엔진의 AUTH_PATH = PARKING_DATA_DIR/auth.json(nicepark.js:15-16)."""
    return data_dir() / "auth.json"


def engine_dir(s: Settings) -> Path | None:
    raw = (s.engines.parking_engine_dir or "").strip()
    return Path(raw).expanduser() if raw else None


def engine_file(s: Settings) -> Path | None:
    d = engine_dir(s)
    return d / ENGINE_REL if d is not None else None


def electron_browsers(root: Path | None) -> Path | None:
    """Electron 설치본(`…/resources/app`)이면 동봉 Chromium 폴더 `…/resources/pw-browsers`(4-6)."""
    if root is None:
        return None
    if root.name.lower() != "app" or root.parent.name.lower() != "resources":
        return None
    pw = root.parent / "pw-browsers"
    return pw if pw.is_dir() else None


def sha256_file(path: Path) -> str | None:
    import hashlib
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def verified(sha: str | None) -> bool:
    return bool(sha) and sha[:16] in VERIFIED_ENGINE_SHA256


def wrapper_env(s: Settings, *, journal: Path | None = None) -> dict[str, str]:
    """래퍼 환경변수. 자격증명은 넣지 않는다(stdin으로만)."""
    root = engine_dir(s)
    env = dict(os.environ)
    for k in ("PARKING_ENGINE", "PARKING_JOURNAL", "PARKING_DATA_DIR"):
        env.pop(k, None)
    env["PARKING_ENGINE"] = str(engine_file(s) or "")
    env["PARKING_DATA_DIR"] = str(data_dir())
    if journal is not None:
        env["PARKING_JOURNAL"] = str(journal)
    pw = electron_browsers(root)
    if pw is not None:
        env["PLAYWRIGHT_BROWSERS_PATH"] = str(pw)
    return env


def node_for(s: Settings) -> str | None:
    return find_node(s.exporter.node_path)


def require_runnable(s: Settings) -> str:
    """실행 전 확인. node 경로를 돌려준다. 없으면 EngineMissing."""
    node = node_for(s)
    if node is None:
        raise EngineMissing("node를 찾지 못했습니다. Node.js 20 이상을 설치하거나 설정에서 node 경로를 지정하세요.")
    f = engine_file(s)
    if f is None:
        raise EngineMissing("주차 엔진 폴더가 정해지지 않았습니다. 설정 > 주차에서 주차등록 런처 폴더를 고르세요.")
    if not f.is_file():
        raise EngineMissing(f"주차 엔진 파일을 찾지 못했습니다: {f}. 설정 > 주차의 엔진 폴더를 확인하세요.")
    return node


def credentials() -> dict[str, str] | None:
    """보안 저장소 'nicepark:default'의 {id, pw}. 없거나 꼴이 틀리면 None(값은 어디에도 남기지 않는다)."""
    raw = secret_store.get_secret(secret_store.parking_key())
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict) or not data.get("id") or not data.get("pw"):
        return None
    return {"id": str(data["id"]), "pw": str(data["pw"])}


def spawn_kwargs() -> dict:
    """프로세스 트리째 끝낼 수 있게 새 그룹으로 띄운다(2단계 CLI 공급자와 같은 방식)."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def kill_tree(pid: int | None) -> None:
    """래퍼와 그 자손(Chromium)을 끝낸다. 윈도우는 taskkill /T /F(4-6)."""
    from app.llm.cli import _signal_tree   # 2단계 CLI 공급자와 같은 정리(killpg·taskkill)
    _signal_tree(pid)


# ---- 점검 ------------------------------------------------------------------------

@dataclass
class WrapperOutput:
    code: int | None
    events: list[dict] = field(default_factory=list)

    def first(self, kind: str) -> dict | None:
        return next((e for e in self.events if e.get("type") == kind), None)


def parse_lines(raw: bytes) -> list[dict]:
    """stdout 바이트 → 사건 목록. UTF-8로 명시 디코드하고 줄 끝 \\r을 지운다(윈도우 cp949 회피)."""
    out: list[dict] = []
    for line in raw.decode("utf-8", "replace").split("\n"):
        line = line.rstrip("\r").strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def run_wrapper_sync(node: str, s: Settings, payload: dict, *, timeout: float = CHECK_TIMEOUT_S) -> WrapperOutput:
    """짧은 모드(check)를 동기로 돌린다. stdin은 설정 줄을 쓰고 닫는다."""
    try:
        r = subprocess.run([node, str(WRAPPER)], input=(json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"),
                           capture_output=True, timeout=timeout, env=wrapper_env(s))
    except subprocess.TimeoutExpired as e:
        return WrapperOutput(None, parse_lines(e.stdout or b""))
    except OSError:
        return WrapperOutput(None, [])
    return WrapperOutput(r.returncode, parse_lines(r.stdout or b""))


def run_check(s: Settings) -> ParkingCheck:
    """GET /api/parking/check. 브라우저를 띄우지 않는다(래퍼 check 모드)."""
    problems: list[str] = []
    out = ParkingCheck()
    node = node_for(s)
    if node is None:
        problems.append("node를 찾지 못했습니다. Node.js 20 이상을 설치하세요.")
    else:
        out.node = node_version(node)
        major = node_major(out.node)
        if major is None or major < NODE_MIN_MAJOR:
            problems.append(f"node 버전이 낮습니다({out.node or '알 수 없음'}). Node.js 20 이상이 필요합니다.")
    f = engine_file(s)
    if f is None:
        problems.append("주차 엔진 폴더가 정해지지 않았습니다. 설정 > 주차에서 주차등록 런처 폴더를 고르세요.")
    elif not f.is_file():
        problems.append(f"주차 엔진 파일(automation/nicepark.js)이 없습니다: {f}")
    else:
        out.engine_found = True
        out.engine_sha256 = sha256_file(f)
        out.engine_verified = verified(out.engine_sha256)
        if not out.engine_verified:
            problems.append("주차 엔진 판이 검증 목록에 없습니다(경고 — 실행은 막지 않습니다). 런처를 업데이트했다면 소량으로 먼저 시험하세요.")
    pw_dir = electron_browsers(engine_dir(s))
    if node is not None and out.engine_found:
        res = run_wrapper_sync(node, s, {"mode": "check"})
        chk = res.first("check")
        hello = res.first("hello")
        if hello:
            out.playwright = str(hello.get("playwright") or "") or None
        if chk is None:
            err = res.first("error")
            problems.append("주차 엔진을 불러오지 못했습니다" + (f": {err.get('message')}" if err else "") )
        else:
            exports = [str(x) for x in chk.get("exports") or []]
            missing = [x for x in EXPECTED_EXPORTS if x not in exports]
            if missing:
                problems.append("주차 엔진에 필요한 기능이 없습니다: " + ", ".join(missing))
            out.discounts = [str(x) for x in chk.get("discounts") or []]
            out.chromium = bool(chk.get("chromium"))
            out.session = bool(chk.get("session"))
            if not out.chromium:
                if pw_dir is not None:
                    problems.append("런처에 동봉된 브라우저를 찾지 못했습니다. 주차등록 런처를 다시 설치하세요.")
                else:
                    problems.append("브라우저(Chromium)가 없습니다. 주차등록 런처 폴더에서 "
                                    "`npx playwright install chromium`을 실행하세요.")
        if out.playwright is None:
            problems.append("주차 엔진 폴더에서 playwright를 찾지 못했습니다. 런처 폴더에서 `npm install`을 실행하세요.")
    else:
        out.session = session_path().is_file()
    if not out.session:
        problems.append("주차 세션이 없습니다. 설정 > 주차에서 [세션 만들기]를 누르세요.")
    try:
        out.account_saved = credentials() is not None
    except secret_store.SecretStoreError as e:
        problems.append(str(e))
    if not out.account_saved:
        problems.append("주차 계정이 저장돼 있지 않습니다. 설정 > 주차에서 아이디·비밀번호를 저장하세요.")
    out.problems = problems
    return out
