#!/usr/bin/env bash
# 내보내기 도구 설치 (맥·리눅스): kordoc(버전 고정, OCR 등 선택 의존 제외) + PDF 인쇄용 Chromium.
# install.sh가 부른다. 따로 실행해도 된다. 다시 실행해도 안전하다.
#   사용: bash scripts/install_exporter.sh [--no-browser]
#   --no-browser  Chromium 받기를 건너뛴다(설치된 Chrome·Edge가 있으면 PDF는 그것으로 찍는다)
# 전역 kordoc은 쓰지 않는다(docs/stage2-design.md 5-3). Node가 없으면 설치 방법을 알리고 멈춘다.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
EXPORTER_NODE="$ROOT/backend/app/exporter/node"
VPY="$ROOT/backend/.venv/bin/python"

BROWSER=1
for arg in "$@"; do
  case "$arg" in
    --no-browser) BROWSER=0 ;;
    -h|--help) echo "사용: bash scripts/install_exporter.sh [--no-browser]"; exit 0 ;;
    *) echo "알 수 없는 옵션: $arg" >&2; exit 2 ;;
  esac
done

say()  { printf '\n==> %s\n' "$*"; }
fail() { printf '\n[중단] %s\n' "$*" >&2; exit 1; }

say "내보내기 도구: Node 20 이상 확인"
if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  fail "Node.js(npm 포함)가 없습니다.
  https://nodejs.org/ 에서 LTS 버전(20 이상)을 설치하거나 'brew install node@20'
  설치한 뒤 이 스크립트를 다시 실행하세요."
fi
NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
if [ "$NODE_MAJOR" -lt 20 ]; then
  fail "Node 버전이 낮습니다($(node --version)). 20 이상으로 올린 뒤 다시 실행하세요."
fi

say "내보내기 도구: kordoc 설치 ($EXPORTER_NODE)"
cd "$EXPORTER_NODE"
if [ -f package-lock.json ]; then
  npm ci --omit=optional --no-audit --no-fund
else
  npm install --omit=optional --no-audit --no-fund
fi
WANT="$(node -p 'require("./package.json").dependencies.kordoc')"
GOT="$(node node_modules/kordoc/dist/cli.js --version)"
if [ "$WANT" != "$GOT" ]; then
  fail "kordoc 버전이 고정값과 다릅니다(고정 $WANT, 설치 $GOT)."
fi
echo "    kordoc $GOT"

if [ "$BROWSER" -eq 1 ]; then
  say "내보내기 도구: PDF 인쇄용 Chromium"
  if [ -x "$VPY" ]; then
    "$VPY" -m playwright install chromium || echo "    [알림] Chromium을 받지 못했습니다. HWPX는 만들 수 있고, 설치된 Chrome·Edge가 있으면 PDF도 그것으로 찍습니다."
  else
    echo "    [알림] 백엔드 가상환경이 없어 Chromium 받기를 건너뜁니다(install.sh를 먼저 실행하세요)."
  fi
fi

say "내보내기 도구 설치 완료"
