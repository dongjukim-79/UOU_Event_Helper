#!/usr/bin/env bash
# 행사도우미 설치 (맥·리눅스). 다시 실행해도 안전하다.
#   사용: bash scripts/install.sh [--dev] [--no-mcp]
#   --dev     시험 도구(pytest 등)까지 설치
#   --no-mcp  Claude 데스크톱 연결 다리([mcp])를 설치하지 않음(기본은 설치를 시도하고, 실패해도 앱 설치는 계속)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"
VENV="$BACKEND/.venv"

DEV=0
MCP=1
for arg in "$@"; do
  case "$arg" in
    --dev) DEV=1 ;;
    --no-mcp) MCP=0 ;;
    -h|--help)
      echo "사용: bash scripts/install.sh [--dev] [--no-mcp]"
      exit 0 ;;
    *)
      echo "알 수 없는 옵션: $arg" >&2
      exit 2 ;;
  esac
done

say()  { printf '\n==> %s\n' "$*"; }
fail() { printf '\n[중단] %s\n' "$*" >&2; exit 1; }

# ---- 1. Python 3.11 이상 찾기 (자동 설치는 하지 않는다) ----------------------
say "Python 3.11 이상 확인"
PY=""
for cand in python3.13 python3.12 python3.11 python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
      PY="$(command -v "$cand")"
      break
    fi
  fi
done
if [ -z "$PY" ]; then
  fail "Python 3.11 이상이 없습니다.
  맥: https://www.python.org/downloads/ 에서 설치하거나 'brew install python@3.12'
  설치한 뒤 이 스크립트를 다시 실행하세요."
fi
echo "    $("$PY" --version 2>&1) ($PY)"

# ---- 2. Node 20 이상 확인 -----------------------------------------------------
say "Node 20 이상 확인"
if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  fail "Node.js(npm 포함)가 없습니다.
  https://nodejs.org/ 에서 LTS 버전(20 이상)을 설치하거나 'brew install node@20'
  설치한 뒤 이 스크립트를 다시 실행하세요."
fi
NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
if [ "$NODE_MAJOR" -lt 20 ]; then
  fail "Node 버전이 낮습니다($(node --version)). 20 이상으로 올린 뒤 다시 실행하세요."
fi
echo "    node $(node --version), npm $(npm --version)"

# ---- 3. 가상환경 (이미 있으면 그대로 쓴다) -----------------------------------
say "백엔드 가상환경 준비 ($VENV)"
VPY="$VENV/bin/python"
if [ -x "$VPY" ] && "$VPY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
  echo "    기존 가상환경을 씁니다."
else
  if [ -d "$VENV" ]; then
    # 깨졌거나 버전이 낮은 가상환경은 새로 만든다
    echo "    기존 가상환경이 쓸 수 없는 상태라 다시 만듭니다."
    rm -rf "$VENV"
  fi
  "$PY" -m venv "$VENV"
fi

say "백엔드 패키지 설치"
"$VPY" -m pip install --upgrade pip >/dev/null
if [ "$DEV" -eq 1 ]; then
  "$VPY" -m pip install -e "$BACKEND[dev]"
else
  "$VPY" -m pip install -e "$BACKEND"
fi

# ---- 3-0. Claude 데스크톱 연결 다리(선택, [mcp]) — 실패해도 앱 설치는 계속한다 --------
if [ "$MCP" -eq 1 ]; then
  say "Claude 데스크톱 연결 다리 설치 (선택)"
  if "$VPY" -m pip install -e "$BACKEND[mcp]"; then
    echo "    연결 다리를 설치했습니다."
  else
    echo "    [알림] 연결 다리를 설치하지 못했습니다. 앱은 그대로 쓸 수 있습니다."
    echo "    Claude 데스크톱 연결이 필요하면 나중에 이 한 줄을 실행하세요:"
    echo "      \"$VPY\" -m pip install -e \"$BACKEND[mcp]\""
  fi
fi

# ---- 3-1. 내보내기 도구(kordoc 고정 설치 + PDF용 Chromium) --------------------
bash "$ROOT/scripts/install_exporter.sh"

# ---- 4. 프런트 빌드 -----------------------------------------------------------
if [ -f "$FRONTEND/package.json" ]; then
  say "프런트 패키지 설치"
  if [ -f "$FRONTEND/package-lock.json" ]; then
    (cd "$FRONTEND" && npm ci)
  else
    (cd "$FRONTEND" && npm install)
  fi
  say "프런트 빌드"
  (cd "$FRONTEND" && npm run build)
else
  echo
  echo "[알림] frontend/package.json 이 없어 프런트 빌드를 건너뜁니다."
fi

# ---- 5. 커밋 전 개인정보 형태 검사 훅 (저장소 사본일 때만) --------------------
if command -v git >/dev/null 2>&1 && git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  say "커밋 전 개인정보 형태 검사 훅 연결"
  CUR_HOOKS="$(git -C "$ROOT" config --local --get core.hooksPath || true)"
  if [ -z "$CUR_HOOKS" ] || [ "$CUR_HOOKS" = ".githooks" ]; then
    git -C "$ROOT" config --local core.hooksPath .githooks
    chmod +x "$ROOT/.githooks/pre-commit" 2>/dev/null || true
    echo "    core.hooksPath = .githooks"
  else
    echo "    [알림] core.hooksPath가 이미 '$CUR_HOOKS'로 잡혀 있어 바꾸지 않습니다."
  fi
fi

say "설치 완료"
echo "    실행: bash scripts/run.sh"
