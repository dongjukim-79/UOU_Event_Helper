"""MCP 커넥터 1차 프런트(docs/mcp-design.md 7-6·12장)가 백엔드 계약과 어긋나지 않는지 원본 글을 읽어 대조한다.

- api.ts: GenerationRecord(kind external·author·note), McpAccessView·McpRegisterHint·MCP_LEVELS가 백엔드 모델·값과 같은가,
  getMcpAccess·putMcpAccess가 실제 라우트를 부르는가
- 생성 기록·비교 화면: 바깥 Claude 배지("바깥 Claude 작성 · 앱 검토 거침")를 같은 순수 함수로 단다
- 설정 화면: 'Claude 데스크톱 연결(MCP)' 카드 — 범위 고르기·재발급·폐기·등록 문구 복사. 토큰을 다루지 않고
  사용자 설정 파일을 고치는 경로를 부르지 않는다
- 2단계 공개: '미리 써 보기 모듈' 후보에서 단계 공개로 열린 모듈을 뺀다
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

import pytest

from app import contracts as c
from app import mcp_access
from app.api import mcp as mcp_api
from app.main import create_app

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"
API_TS = (FRONT / "api.ts").read_text(encoding="utf-8")
PAGES = FRONT / "pages"
CARD = (PAGES / "McpConnectorCard.tsx").read_text(encoding="utf-8")
SETTINGS = (PAGES / "SettingsPage.tsx").read_text(encoding="utf-8")
DOC_PAGE = (PAGES / "DocPage.tsx").read_text(encoding="utf-8")
GENS = (PAGES / "doc" / "generations.ts").read_text(encoding="utf-8")


def _code(text: str) -> str:
    return re.sub(r"/\*[\s\S]*?\*/|//[^\n]*|\{/\*[\s\S]*?\*/\}", "", text)


def ts_interface(name: str) -> str:
    m = re.search(rf"export interface {name}\b[^{{]*\{{", API_TS)
    assert m, f"api.ts에 interface {name}이 없습니다"
    depth, i = 1, m.end()
    while depth:
        ch = API_TS[i]
        depth += ch == "{"
        depth -= ch == "}"
        i += 1
    return API_TS[m.end():i - 1]


def _ts_const_list(name: str) -> list[str]:
    m = re.search(rf"export const {name} = \[([^\]]*)\] as const", API_TS)
    assert m, name
    return re.findall(r"'([^']+)'", m.group(1))


@pytest.mark.parametrize("model,name", [
    (c.GenerationRecord, "GenerationRecord"),
    (mcp_api.AccessScreen, "McpAccessView"),
    (mcp_api.RegisterHint, "McpRegisterHint"),
    (mcp_access.AccessUpdate, "McpAccessUpdate"),
])
def test_ts_interfaces_have_every_backend_field(model, name):
    body = ts_interface(name)
    missing = sorted(f for f in model.model_fields if not re.search(rf"^\s*{f}\??:", body, re.M))
    assert not missing, f"{name}에 없는 칸: {missing}"


def test_generation_kinds_and_levels_match_backend():
    kind = c.GenerationRecord.model_fields["kind"].annotation
    assert set(_ts_const_list("GENERATION_KINDS")) == set(get_args(kind))
    assert "kind: GenerationKind" in ts_interface("GenerationRecord")
    assert tuple(_ts_const_list("MCP_LEVELS")) == mcp_access.LEVELS


def test_mcp_access_calls_hit_real_routes(tmp_path):
    app = create_app(config_dir=tmp_path, token="t", port=8765, frontend_dist=tmp_path / "no-dist")
    routes: set[tuple[str, str]] = set()
    for r in app.router.routes:
        inner = getattr(r, "original_router", None)
        for x in (inner.routes if inner is not None else [r]):
            for m in getattr(x, "methods", None) or ():
                routes.add((m, x.path))
    for fn, method in (("getMcpAccess", "GET"), ("putMcpAccess", "PUT")):
        m = re.search(rf"^\s*{fn}: [^\n]*", API_TS, re.M)
        assert m, fn
        assert f"'{method}', '/api/mcp/access'" in m.group(0), fn
        assert (method, "/api/mcp/access") in routes


def test_external_badge_on_history_and_compare():
    assert "'바깥 Claude 작성 · 앱 검토 거침'" in GENS and "g.kind !== 'external'" in GENS and "g.provider_id" in GENS
    code = _code(DOC_PAGE)
    # 생성 이력 한 줄, 비교 화면 제목, 새 생성본 알림 — 셋 다 같은 함수
    assert code.count("externalSourceLabel(g)") >= 1
    assert "externalSourceLabel(viewing.rec)" in code
    assert "externalSourceLabel(newest)" in code


def test_settings_page_shows_mcp_card():
    assert "import McpConnectorCard from './McpConnectorCard'" in SETTINGS
    # 적용 안 한 범위를 설정 화면의 아래 저장 막대·떠나기 확인 창이 함께 알리도록 onPendingChange로 받는다
    code = _code(SETTINGS)
    assert "<McpConnectorCard onPendingChange={setMcpPending} />" in code
    assert "useLeaveGuard(dirty || mcpPending)" in code
    assert "Claude 데스크톱 연결 (MCP)" in CARD


def test_mcp_card_controls_and_copy_buttons():
    code = _code(CARD)
    assert "api.putMcpAccess(level)" in code and re.search(r"api\s*\.getMcpAccess\(\)", code)
    assert "apply('off'" in code                           # 폐기
    assert "apply(view.level" in code                      # 같은 수준으로 재발급
    assert "MCP_LEVELS.map" in code                        # 범위 고르기
    assert "const reg = view?.registration" in code                # 등록 문구는 reg로 줄여 쓴다
    assert "reg.desktop_json" in code and "reg.desktop_entry" in code and "reg.claude_code" in code
    assert code.count("copyText(") == 1 and "데스크톱 설정 조각 복사" in code and "claude mcp add 명령 복사" in code


def test_mcp_card_never_handles_token_or_user_config():
    code = _code(CARD)
    for bad in ("localStorage", "sessionStorage", "console.", "mcp_token", "putSettings", "putSecret", "dangerouslySetInnerHTML"):
        assert bad not in code, bad
    # api.ts의 브라우저 호출은 토큰을 받지 않는다(서버도 내주지 않는다)
    assert "token" not in ts_interface("McpAccessView")


def test_preview_candidates_exclude_stage_opened_modules():
    code = _code(SETTINGS)
    assert "modules.filter((m) => !m.implemented || m.preview)" in code
    assert "previewIds.includes(m.id))" not in code.split("previewCandidates =")[1].split("\n")[0]
