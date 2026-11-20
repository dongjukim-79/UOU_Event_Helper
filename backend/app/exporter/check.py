"""내보내기 점검(설정 > 내보내기 점검, docs/stage2-design.md 5-3): Node·kordoc·Chromium 상태."""
from __future__ import annotations

from pydantic import BaseModel, Field

from app.exporter import kordoc as kd
from app.exporter.pdf import find_browser


class ToolStatus(BaseModel):
    ok: bool
    version: str | None = None
    detail: str = ""                    # 경로 또는 안내 문구(한국어)


class ExporterCheck(BaseModel):
    """GET /api/exporter/check 응답."""
    ok: bool                            # HWPX·PDF를 모두 만들 수 있음
    hwpx_ok: bool                       # Node + kordoc(고정 버전)
    pdf_ok: bool                        # hwpx_ok + 인쇄 브라우저
    node: ToolStatus
    kordoc: ToolStatus
    kordoc_expected: str = kd.KORDOC_VERSION
    playwright: ToolStatus
    chromium: ToolStatus                # detail: 쓰는 브라우저 종류와 경로
    messages: list[str] = Field(default_factory=list)   # 사용자가 할 일


def run_check(node_path: str | None = None, *, run_kordoc: bool = True) -> ExporterCheck:
    msgs: list[str] = []
    # ---- Node
    node = kd.find_node(node_path)
    nver = kd.node_version(node) if node else None
    major = kd.node_major(nver)
    node_ok = bool(node and major is not None and major >= kd.NODE_MIN_MAJOR)
    if not node:
        msgs.append("Node.js가 없습니다. Node 20 이상(LTS)을 설치한 뒤 설치 스크립트를 다시 실행하세요.")
    elif not node_ok:
        msgs.append(f"Node 버전이 낮습니다({nver or '확인 불가'}). 20 이상으로 올리세요.")
    node_st = ToolStatus(ok=node_ok, version=nver, detail=node or "")

    # ---- kordoc(고정 설치본)
    installed = kd.installed_version()
    k_ok = False
    k_detail = str(kd.cli_path())
    k_ver = installed
    if installed is None:
        msgs.append("내보내기 도구(kordoc)가 설치되지 않았습니다. scripts/install_exporter.sh(윈도우는 install_exporter.ps1)를 실행하세요.")
    elif installed != kd.KORDOC_VERSION:
        msgs.append(f"kordoc 버전이 고정값과 다릅니다(설치 {installed}, 고정 {kd.KORDOC_VERSION}). 설치 스크립트를 다시 실행하세요.")
    elif node_ok and run_kordoc:
        try:
            k_ver = kd.Kordoc(node=node).version()   # type: ignore[arg-type]
            k_ok = k_ver == kd.KORDOC_VERSION
            if not k_ok:
                msgs.append(f"kordoc 실행 결과 버전이 다릅니다({k_ver}).")
        except kd.ExporterError as e:
            msgs.append(str(e))
    else:
        k_ok = node_ok
    kordoc_st = ToolStatus(ok=k_ok, version=k_ver, detail=k_detail)

    # ---- Playwright·브라우저(실행하지 않고 찾기만)
    b = find_browser()
    pw_st = ToolStatus(ok=b.playwright_version is not None, version=b.playwright_version,
                       detail="" if b.playwright_version else "Python playwright 패키지가 없습니다.")
    if b.ok:
        how = {"playwright-chromium": "Playwright Chromium", "chrome": "설치된 Chrome", "msedge": "설치된 Edge"}.get(b.how, b.how)
        ch_st = ToolStatus(ok=True, detail=f"{how}: {b.detail}")
    else:
        ch_st = ToolStatus(ok=False, detail=b.detail)
        msgs.append("PDF용 브라우저가 없습니다. 설치 스크립트를 다시 실행하거나 "
                    "'.venv의 python -m playwright install chromium'을 실행하세요. HWPX는 그대로 만들 수 있습니다.")

    hwpx_ok = node_ok and k_ok
    pdf_ok = hwpx_ok and b.ok
    return ExporterCheck(ok=hwpx_ok and pdf_ok, hwpx_ok=hwpx_ok, pdf_ok=pdf_ok, node=node_st,
                         kordoc=kordoc_st, playwright=pw_st, chromium=ch_st, messages=msgs)
