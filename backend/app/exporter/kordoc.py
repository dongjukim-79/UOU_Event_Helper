"""kordoc 자식 프로세스 래퍼(docs/stage2-design.md 5-1·5-3).

- 전역 kordoc을 찾지 않는다. 이 패키지의 `node/`에 `npm ci --omit=optional`로 고정 설치한
  `node/node_modules/kordoc/dist/cli.js`를 `node`로 직접 부른다(이 맥에는 4.9.1·3.3.0·4.24.59가 섞여 있었다).
- 상주 프로세스 없이 매번 띄운다(generate·render 콜드 스타트 약 0.25초, 실측).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

KORDOC_VERSION = "4.24.80"          # node/package.json과 같아야 한다. 올릴 때는 regress 표본 비교를 통과한 뒤에만
NODE_MIN_MAJOR = 20                 # kordoc 4.24.x engines.node >=20
NODE_DIR = Path(__file__).resolve().parent / "node"
ENV_NODE = "UOU_EVENT_HELPER_NODE"  # 시험·특수 설치용 node 경로 덮어쓰기(설정의 exporter.node_path가 우선)
DEFAULT_TIMEOUT_S = 60.0

# kordoc 문서 검수가 내는 경고 중 이 앱 원고에 맞지 않는 것(화면에 띄우지 않는다)
_NOISE = ("요약박스", "LOGIC_BASIS_NO_FACT")


class ExporterError(RuntimeError):
    """내보내기 도구 실행 실패. 메시지는 화면에 그대로 보여 줄 한국어."""


@dataclass
class GenerateResult:
    output: Path
    preset: str | None = None
    warnings: list[str] = field(default_factory=list)


def cli_path(node_dir: Path | None = None) -> Path:
    return (node_dir or NODE_DIR) / "node_modules" / "kordoc" / "dist" / "cli.js"


def installed_version(node_dir: Path | None = None) -> str | None:
    """설치된 kordoc의 package.json 버전(실행하지 않고 읽음). 없으면 None."""
    pkg = (node_dir or NODE_DIR) / "node_modules" / "kordoc" / "package.json"
    try:
        return str(json.loads(pkg.read_text(encoding="utf-8")).get("version") or "") or None
    except (OSError, ValueError):
        return None


def find_node(node_path: str | None = None) -> str | None:
    """node 실행 파일. 설정값 → 환경변수 → PATH 순. 못 찾으면 None."""
    for cand in (node_path, os.environ.get(ENV_NODE)):
        if cand:
            p = Path(cand).expanduser()
            if p.is_file() and os.access(p, os.X_OK):
                return str(p)
            found = shutil.which(cand)
            if found:
                return found
    return shutil.which("node")


def node_version(node: str) -> str | None:
    """'v22.22.3' 꼴. 실행 실패면 None."""
    try:
        r = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    out = (r.stdout or "").strip()
    return out if r.returncode == 0 and out.startswith("v") else None


def node_major(version: str | None) -> int | None:
    m = re.match(r"v?(\d+)", version or "")
    return int(m.group(1)) if m else None


@dataclass
class Kordoc:
    """고정 설치 kordoc 하나를 부르는 손잡이."""
    node: str
    node_dir: Path = NODE_DIR
    timeout_s: float = DEFAULT_TIMEOUT_S

    @classmethod
    def locate(cls, node_path: str | None = None, node_dir: Path | None = None) -> "Kordoc":
        """node와 kordoc을 찾고, 없으면 무엇이 빠졌는지 알리는 ExporterError."""
        node = find_node(node_path)
        if not node:
            raise ExporterError("Node.js를 찾을 수 없습니다. Node 20 이상을 설치한 뒤 설치 스크립트를 다시 실행하세요.")
        major = node_major(node_version(node))
        if major is None or major < NODE_MIN_MAJOR:
            raise ExporterError(f"Node 버전이 낮거나 실행되지 않습니다({node}). Node {NODE_MIN_MAJOR} 이상이 필요합니다.")
        nd = node_dir or NODE_DIR
        if not cli_path(nd).is_file():
            raise ExporterError("내보내기 도구(kordoc)가 설치되지 않았습니다. 설치 스크립트를 다시 실행하세요"
                                "(scripts/install_exporter.sh 또는 install_exporter.ps1).")
        return cls(node=node, node_dir=nd)

    # ---- 실행 ----------------------------------------------------------------
    def run(self, args: list[str], *, input_text: str | None = None,
            timeout_s: float | None = None, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        """extra_env: 이번 호출에만 더하는 환경 변수(가져오기 읽기는 KORDOC_OFFLINE=1, docs/event-import-design.md 2-1)."""
        cmd = [self.node, str(cli_path(self.node_dir)), *args]
        env = dict(os.environ)
        env.setdefault("NO_COLOR", "1")
        if extra_env:
            env.update(extra_env)
        try:
            return subprocess.run(
                cmd, input=input_text, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=timeout_s or self.timeout_s, env=env,
            )
        except subprocess.TimeoutExpired as e:
            raise ExporterError(f"kordoc {args[0]}이(가) {int(e.timeout)}초 안에 끝나지 않았습니다.") from e
        except OSError as e:
            raise ExporterError(f"kordoc을 실행하지 못했습니다: {e}") from e

    def version(self) -> str | None:
        r = self.run(["--version"], timeout_s=20)
        out = (r.stdout or "").strip()
        return out if r.returncode == 0 and out else None

    def generate(self, markdown: str, output: Path, options: list[str]) -> GenerateResult:
        """Markdown(stdin) → HWPX. options는 build_generate_options로 만든다."""
        output.parent.mkdir(parents=True, exist_ok=True)
        r = self.run(["generate", "-", "-o", str(output), "--json", "--silent", *options], input_text=markdown)
        if r.returncode != 0 or not output.is_file():
            raise ExporterError("HWPX를 만들지 못했습니다: " + _tail(r.stderr or r.stdout))
        info: dict = {}
        for line in reversed((r.stdout or "").splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    info = json.loads(line)
                except ValueError:
                    pass
                break
        warnings = [w for w in info.get("warnings", []) if isinstance(w, str) and not any(n in w for n in _NOISE)]
        return GenerateResult(output=output, preset=info.get("preset"), warnings=warnings)

    def validate(self, path: Path) -> list[str]:
        """구조 검증. 문제 목록(비면 통과)."""
        r = self.run(["validate", str(path), "--json"])
        out = (r.stdout or "").strip()
        try:
            data = json.loads(out[out.index("{"):])     # 여러 줄로 들여 쓴 JSON
        except ValueError:
            return ["kordoc validate 결과를 읽지 못했습니다: " + _tail(r.stderr or r.stdout)]
        if data.get("ok"):
            return []
        issues = data.get("issues") or []
        return [i if isinstance(i, str) else json.dumps(i, ensure_ascii=False) for i in issues] or ["구조 검증 실패"]

    def render_svg(self, path: Path, out_dir: Path) -> list[Path]:
        """쪽별 SVG(page_001.svg …). 순서대로 돌려준다."""
        out_dir.mkdir(parents=True, exist_ok=True)
        for old in out_dir.glob("page_*.svg"):
            old.unlink()
        r = self.run(["render", str(path), "--format", "svg", "-d", str(out_dir), "--silent"])
        pages = sorted(out_dir.glob("page_*.svg"))
        if r.returncode != 0 or not pages:
            raise ExporterError("쪽 그림(SVG)을 만들지 못했습니다: " + _tail(r.stderr or r.stdout))
        return pages


def _tail(text: str | None, n: int = 400) -> str:
    t = (text or "").strip()
    return t[-n:] if t else "(출력 없음)"


# ---- generate 옵션 ----------------------------------------------------------------

# 모듈 id → kordoc 프리셋(견본이 없을 때, 4-4). 공문 미리보기는 기안문.
PRESET_BY_MODULE = {
    "plan": "계획서",
    "budget_table": "보고서",
    "venue": "보고서",
    "scenario": "보고서",
    "press": "보도자료",
}
PRESET_BY_DOC_KIND = {"report": "보고서", "table": "보고서", "scenario": "보고서", "press": "보도자료", "official": "기안문"}
OFFICIAL_PRESET = "기안문"
ATTACHMENT_PRESET = "보고서"


def _spec_value(v: str) -> str:
    """--doc-head 'k=v,k=v' 값에 들어갈 수 없는 쉼표·등호를 전각으로 바꾼다."""
    return v.replace(",", "，").replace("=", "＝").replace("\n", " ").strip()


def font_options(font: str) -> list[str]:
    """견본이 없을 때의 기본 서체(decisions.md 5장: 신명조). 제목표 글꼴은 프리셋 그대로 둔다."""
    f = _spec_value(font)
    return ["--fonts", f"body={f},heading={f},table={f},ref={f}"]


def build_generate_options(
    *,
    preset: str | None = None,
    template: Path | None = None,
    total_row: str = "bottom",
    font: str | None = "신명조",
    doc_head: dict[str, str] | None = None,
    end_mark: bool | None = None,
) -> list[str]:
    """kordoc generate 옵션. 견본(--template)이 있으면 프리셋·서식 옵션을 함께 줄 수 없다(kordoc 규칙)."""
    opts: list[str] = []
    if template is not None:
        opts += ["--template", str(template)]
    else:
        opts += ["--preset", preset or "보고서"]
        if font:
            opts += font_options(font)
    if total_row in ("top", "bottom", "keep"):
        opts += ["--total-row", total_row]
    if doc_head and template is None:
        spec = ",".join(f"{k}={_spec_value(v)}" for k, v in doc_head.items() if v and v.strip())
        if spec:
            opts += ["--doc-head", spec]
    if end_mark is False:
        opts += ["--no-end-mark"]
    return opts
