"""kordoc 호출 어댑터 — 양식 묶음 등록에 필요한 두 가지(.hwp → .hwpx 변환, 역할 표 뽑기)만.

kordoc 래퍼는 F 단위(app/exporter/kordoc.py의 `Kordoc`)가 만든다. 있으면 그것으로 부르고(Node 버전 검사 포함),
없으면 F가 고정 설치한 kordoc(app/exporter/node/node_modules/kordoc)을 직접 부른다.
전역 설치 kordoc은 찾지 않는다(버전이 섞여 있음, docs/stage2-design.md 5-3).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

ENV_CLI = "UOU_EVENT_HELPER_KORDOC_CLI"   # cli.js 경로를 직접 줄 때(시험·개발)
_APP_CLI = Path(__file__).resolve().parents[1] / "exporter" / "node" / "node_modules" / "kordoc" / "dist" / "cli.js"


class KordocUnavailable(RuntimeError):
    """Node 또는 kordoc이 없을 때. 한국어 안내를 담는다."""


class KordocFailed(RuntimeError):
    """kordoc이 실패했을 때."""


@dataclass
class Completed:
    returncode: int
    stdout: str
    stderr: str


def cli_path() -> Path | None:
    env = os.environ.get(ENV_CLI)
    if env:
        p = Path(env).expanduser()
        return p if p.is_file() else None
    return _APP_CLI if _APP_CLI.is_file() else None


def _node(node_path: str | None) -> str | None:
    if node_path:
        return node_path if Path(node_path).is_file() else None
    return shutil.which("node")


def _f_module():
    """F 단위 래퍼(app.exporter.kordoc). 없으면 None."""
    try:
        from app.exporter import kordoc as f_kordoc
    except Exception:
        return None
    return f_kordoc if hasattr(f_kordoc, "Kordoc") else None


def available(node_path: str | None = None) -> bool:
    if os.environ.get(ENV_CLI):
        return cli_path() is not None and _node(node_path) is not None
    fk = _f_module()
    if fk is not None:
        try:
            fk.Kordoc.locate(node_path)
            return True
        except fk.ExporterError:
            return False
    return cli_path() is not None and _node(node_path) is not None


def run_kordoc(args: list[str], *, timeout: float = 60, node_path: str | None = None) -> Completed:
    """kordoc 하위 명령 실행. 셸을 거치지 않는다.

    F 래퍼(Kordoc.locate(...).run)를 우선 쓰고, 환경변수 ENV_CLI가 있으면(시험·개발) 그 cli.js를 직접 부른다.
    """
    fk = None if os.environ.get(ENV_CLI) else _f_module()
    if fk is not None:
        try:
            k = fk.Kordoc.locate(node_path)
        except fk.ExporterError as e:
            raise KordocUnavailable(str(e)) from e
        try:
            r = k.run(args, timeout_s=timeout)
        except fk.ExporterError as e:
            raise KordocFailed(str(e)) from e
        return Completed(r.returncode, r.stdout or "", r.stderr or "")
    cli = cli_path()
    node = _node(node_path)
    if cli is None or node is None:
        raise KordocUnavailable(
            "kordoc이 설치되어 있지 않아 이 작업을 할 수 없습니다. 설정 > 내보내기 점검에서 Node.js와 kordoc 설치를 확인하세요.")
    try:
        p = subprocess.run([node, str(cli), *args], capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as e:
        raise KordocFailed(f"kordoc이 {timeout:.0f}초 안에 끝나지 않았습니다") from e
    except OSError as e:
        raise KordocUnavailable(f"Node.js를 실행하지 못했습니다: {e}") from e
    return Completed(p.returncode, p.stdout, p.stderr)


def _json_tail(text: str) -> dict:
    i = text.find("{")
    if i < 0:
        raise KordocFailed("kordoc 결과를 읽지 못했습니다")
    try:
        return json.loads(text[i:])
    except json.JSONDecodeError as e:
        raise KordocFailed("kordoc 결과를 읽지 못했습니다") from e


def to_hwpx(hwp: bytes, *, node_path: str | None = None, timeout: float = 120) -> bytes:
    """HWP 5.x 바이트 → HWPX 바이트. 원본은 임시 폴더에만 두고 끝나면 지운다."""
    with tempfile.TemporaryDirectory(prefix="ueh-hwp-") as d:
        src = Path(d) / "sample.hwp"
        dst = Path(d) / "sample.hwpx"
        src.write_bytes(hwp)
        r = run_kordoc(["to-hwpx", str(src), "-o", str(dst), "--json"], timeout=timeout, node_path=node_path)
        if r.returncode != 0 or not dst.is_file():
            raise KordocFailed("HWP를 HWPX로 바꾸지 못했습니다. 한글에서 HWPX(.hwpx)로 다시 저장해 올리세요.")
        return dst.read_bytes()


def pack_roles(hwpx: bytes, *, node_path: str | None = None, timeout: float = 60) -> dict:
    """`kordoc pack build`로 견본의 역할 표를 뽑는다(pack.json의 kinds.report 항목).

    반드시 정제본을 넘긴다 — kordoc 자체 정제는 꼬리말 글을 남긴다(실측, 2026-11-16).
    """
    with tempfile.TemporaryDirectory(prefix="ueh-pack-") as d:
        src = Path(d) / "sample.hwpx"
        out = Path(d) / "sample.kpack"
        src.write_bytes(hwpx)
        r = run_kordoc(["pack", "build", str(src), "--name", "bundle", "--kind", "report", "-o", str(out), "--json"],
                       timeout=timeout, node_path=node_path)
        if r.returncode != 0:
            raise KordocFailed("견본의 서식 역할을 읽지 못했습니다")
        try:
            data = _json_tail(r.stdout)
            kind = data["manifest"]["kinds"]["report"]
        except (KeyError, TypeError):
            # --json 출력이 없으면 kpack 안 pack.json을 읽는다
            try:
                with zipfile.ZipFile(out) as z:
                    kind = json.loads(z.read("pack.json"))["kinds"]["report"]
            except Exception as e:
                raise KordocFailed("견본의 서식 역할을 읽지 못했습니다") from e
        return kind


def version(*, node_path: str | None = None) -> str:
    try:
        r = run_kordoc(["--version"], timeout=20, node_path=node_path)
    except (KordocUnavailable, KordocFailed):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""
