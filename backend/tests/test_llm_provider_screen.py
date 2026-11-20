"""2026-11-20 대표 결정(D1~D9)에 맞춘 프런트 원문 대조 — 공급자 종류·처음 실행·설정·가림 화면 제거.

프런트에는 단위 시험 틀이 없으므로 다른 단계 관례대로 원문을 읽어 고정한다.
"""
from __future__ import annotations

import re
from pathlib import Path

from app.llm import base
from app.api import system

FRONT = Path(__file__).resolve().parents[2] / "frontend" / "src"
API = (FRONT / "api.ts").read_text(encoding="utf-8")
EDITOR = (FRONT / "ProviderEditor.tsx").read_text(encoding="utf-8")
SETUP = (FRONT / "pages" / "SetupPage.tsx").read_text(encoding="utf-8")
SETTINGS = (FRONT / "pages" / "SettingsPage.tsx").read_text(encoding="utf-8")


def _code(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return "\n".join(re.sub(r"(^|\s)//.*$", "", line) for line in src.splitlines())


def _all_sources() -> dict[str, str]:
    return {str(p.relative_to(FRONT)): p.read_text(encoding="utf-8")
            for p in FRONT.rglob("*") if p.suffix in (".ts", ".tsx", ".css")}


def _list_literal(name: str) -> list[str]:
    m = re.search(rf"export const {name} = \[([^\]]*)\]", API)
    assert m, name
    return re.findall(r"'([a-z_]+)'", m.group(1))


def test_provider_kinds_order_matches_backend():
    """구독 CLI 셋(클로드가 맨 앞) 다음에 고급·옵션 API 넷 — 백엔드 CLI_KINDS·API_KINDS와 같다."""
    assert _list_literal("CLI_PROVIDER_KINDS") == list(base.CLI_KINDS)
    assert _list_literal("API_PROVIDER_KINDS") == list(base.API_KINDS)
    assert "export const PROVIDER_KINDS = [...CLI_PROVIDER_KINDS, ...API_PROVIDER_KINDS]" in API
    assert "cli_claude: '클로드 (기본 · 구독 CLI)'" in API
    assert "openai_compat: 'OpenAI 호환 API 주소'" in API
    assert f"DEFAULT_TIMEOUT_CLI_S = {int(base.DEFAULT_TIMEOUT_CLI_S)}" in API
    assert f"DEFAULT_TIMEOUT_API_S = {int(base.DEFAULT_TIMEOUT_API_S)}" in API


def test_blank_provider_is_claude_cli():
    """새 공급자 초기값 = cli_claude, 동시 1, 300초(D1·D8)."""
    code = _code(EDITOR)
    assert "kind: ProviderKind = 'cli_claude'" in code
    assert "timeout_s: defaultTimeoutFor(kind)" in code and "concurrency: defaultConcurrencyFor(kind)" in code
    assert "isCliKind(kind) ? 1" in code
    assert '<optgroup label="고급·옵션 (API)">' in code


def test_provider_status_fields_match_backend():
    for f in ("installed", "version", "logged_in", "guide", "alternatives"):
        assert f in base.ProviderStatus.model_fields
        assert re.search(rf"\n  {f}\?: ", API), f
    code = _code(EDITOR)
    assert "status.guide" in code and "status.alternatives" in code and "status.logged_in" in code


def test_check_routes_exist():
    routes = {(m, r.path) for r in system.router.routes for m in getattr(r, "methods", ())}
    prefix = system.router.prefix
    assert ("POST", f"{prefix}/providers/check") in routes
    assert ("POST", f"{prefix}/providers/{{provider_id}}/check") in routes
    assert f"request<ProviderStatus>('POST', '{prefix}/providers/check', config)" in API


def test_setup_checks_claude_cli_first():
    code = _code(SETUP)
    assert "providerFor('cli_claude', [])" in code
    assert "autoRun={isCliKind(provider.kind)}" in code and "useSaved={false}" in code
    assert "default_provider: named.id" in code
    assert "고급·옵션" in code


def test_settings_has_no_precise_or_locality():
    code = _code(SETTINGS)
    assert "precise" not in code and "localityOf" not in code and "external_model_allowed" not in code
    assert "고급·옵션" in code and 'className="advanced-providers"' in code


def test_no_masking_or_locality_left_in_frontend():
    """D3·D4·D6: 가림·이름 확인·학내/학외 판정·정밀 모드의 흔적이 프런트 어디에도 없다."""
    assert not (FRONT / "pages" / "doc" / "MaskConfirm.tsx").exists()
    banned = re.compile(r"MaskConfirm|MaskCheck|maskCheck|mask-check|mask_check|names_confirmed|masked_counts|"
                        r"send_affiliation|LocalityBadge|localityOf|isOnpremUrl|EXTERNAL_KINDS|precise|"
                        r"온프레미스|학내|자체 서버|정밀 모드|DGX|B300|Qwen|external_model_allowed")
    hits = [f"{name}: {m.group(0)}" for name, src in _all_sources().items() for m in banned.finditer(src)]
    assert hits == []
