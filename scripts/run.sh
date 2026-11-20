#!/usr/bin/env bash
# 행사도우미 실행 (맥·리눅스). 먼저 scripts/install.sh 를 실행해 두어야 한다.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$ROOT/backend"
VPY="$BACKEND/.venv/bin/python"

if [ ! -x "$VPY" ]; then
  echo "[중단] 가상환경이 없습니다. 먼저 'bash scripts/install.sh' 를 실행하세요." >&2
  exit 1
fi

if [ ! -f "$ROOT/frontend/dist/index.html" ] && [ "${UOU_EVENT_HELPER_DEV:-}" != "1" ]; then
  echo "[알림] 빌드된 화면(frontend/dist)이 없습니다. 'bash scripts/install.sh' 를 다시 실행하세요." >&2
fi

# 작업 폴더를 backend 로 두어야 app 패키지를 찾는다
cd "$BACKEND"
exec "$VPY" -c "from app.main import run; run()"
