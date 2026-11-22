"""공급자 점검이 실패했을 때 보여 줄 설치·로그인 방법과 다른 선택지(D7).

명령은 각 CLI의 공식 설치 방법이다. 화면은 한 줄씩 보여 주되 `…`로 감싼 명령은 명령 상자로 그린다.
"""
from __future__ import annotations

import sys

CLI_NAMES = {"cli_claude": "클로드(claude)", "cli_codex": "코덱스(codex)", "cli_gemini": "제미나이(gemini)"}

# 클로드는 공식 설치 스크립트(네이티브 설치)를 먼저 권한다. npm -g 설치는 맥에서 권한 오류(EACCES)가 잦다.
# 명령은 `…`로 감싸 둔다 — 화면(ProviderStatusView)은 이 부분을 명령 상자로 그리고 역따옴표는 보이지 않는다.
_CLAUDE_INSTALL_POSIX = "설치: 터미널에서 `curl -fsSL https://claude.ai/install.sh | bash`를 실행하세요(Node.js가 없어도 됩니다)."
_CLAUDE_INSTALL_WIN = "설치: PowerShell에서 `irm https://claude.ai/install.ps1 | iex`를 실행하세요(Node.js가 없어도 됩니다)."
CLAUDE_INSTALL_NPM = "다른 방법: Node.js 18 이상이 있으면 `npm install -g @anthropic-ai/claude-code`로도 설치할 수 있습니다."


def _claude_install() -> str:
    return _CLAUDE_INSTALL_WIN if sys.platform == "win32" else _CLAUDE_INSTALL_POSIX


INSTALL = {
    "cli_claude": _claude_install(),
    "cli_codex": "설치: 터미널에서 `npm install -g @openai/codex`를 실행하세요(Node.js 18 이상 필요).",
    "cli_gemini": "설치: 터미널에서 `npm install -g @google/gemini-cli`를 실행하세요(Node.js 20 이상 필요).",
}
LOGIN = {
    "cli_claude": "로그인: 터미널에서 `claude`를 한 번 실행해 구독 계정으로 로그인(/login)한 뒤 [연결 시험]을 다시 누르세요.",
    "cli_codex": "로그인: 터미널에서 `codex login`을 실행해 ChatGPT 계정으로 로그인한 뒤 [연결 시험]을 다시 누르세요.",
    "cli_gemini": "로그인: 터미널에서 `gemini`를 한 번 실행해 Google 계정으로 로그인한 뒤 [연결 시험]을 다시 누르세요.",
}
PATH_HINT = "설치했는데도 찾지 못하면 앱을 껐다가 다시 켜세요(설치 직후에는 앱이 새 프로그램을 바로 찾지 못할 수 있습니다)."
API_GUIDE = "설정에서 API 키를 다시 입력하고 모델 이름·주소를 확인한 뒤 [연결 시험]을 다시 누르세요."
API_ALTERNATIVE = "고급·옵션: 개인 API 키 공급자(Anthropic·OpenAI·Gemini API) 또는 OpenAI 호환 API 주소를 추가할 수 있습니다."

# 실패 글에 이 낱말이 있으면 로그인·인증 문제로 본다(소문자로 비교).
_LOGIN_WORDS = ("login", "log in", "logged", "not authenticated", "unauthorized", "authentication",
                "auth", "401", "api key", "credential", "oauth", "로그인", "인증")


def looks_like_login_error(text: str) -> bool:
    t = (text or "").lower()
    return any(w in t for w in _LOGIN_WORDS)


def install_lines(kind: str) -> list[str]:
    """설치 방법 줄 — 클로드는 공식 설치 스크립트 + npm 대안, 나머지는 npm 한 줄."""
    if kind == "cli_claude":
        return [INSTALL["cli_claude"], CLAUDE_INSTALL_NPM]
    line = INSTALL.get(kind)
    return [line] if line else []


def install_guide(kind: str) -> list[str]:
    return [line for line in (*install_lines(kind), LOGIN.get(kind), PATH_HINT) if line]


def login_guide(kind: str) -> list[str]:
    line = LOGIN.get(kind)
    return [line] if line else [API_GUIDE]


def alternatives(kind: str) -> list[str]:
    """이 공급자 말고 쓸 수 있는 선택지 — 다른 CLI(대등한 선택지, D1)와 고급·옵션 API(D2)."""
    others = [name for k, name in CLI_NAMES.items() if k != kind]
    out = [f"다른 구독 CLI: {' · '.join(others)} — 설정에서 공급자를 추가하고 기본 공급자로 고를 수 있습니다."]
    if kind in CLI_NAMES:
        out.append(API_ALTERNATIVE)
    return out
