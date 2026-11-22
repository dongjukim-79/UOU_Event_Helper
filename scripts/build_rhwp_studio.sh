#!/usr/bin/env bash
# 한글 편집기(rhwp-studio) 빌드 — 앱 안 /rhwp/ 로 내주는 편집기를 vendor/rhwp-studio/ 에 만든다(결정 42).
#
#   사용: bash scripts/build_rhwp_studio.sh [rhwp 소스 폴더]
#
# - 판은 하나로 고정한다(RHWP_VERSION). 소스(rhwp-studio)와 WASM(@rhwp/core)을 같은 판으로 맞춘다.
#   WASM은 같은 판으로 npm에 공개된 @rhwp/core를 쓴다(Rust 빌드 없이 같은 결과). 직접 컴파일하려면
#   rhwp 소스에서 `wasm-pack build --target web --out-dir pkg` 를 한 뒤 RHWP_USE_LOCAL_PKG=1 로 실행한다.
# - 외부로 나가는 것을 끈다: AI 도우미 빼기(RHWP_WITHOUT_AI), 외부 웹 글꼴 끄기(RHWP_DISABLE_EXTERNAL_WEBFONTS),
#   HwpCtrl 빼기(RHWP_WITHOUT_HWPCTRL). 서비스 워커(PWA)와 견본 문서(samples)도 지운다.
# - 동료 PC는 이 스크립트를 돌릴 필요가 없다. 만든 vendor/rhwp-studio/ 가 저장소에 들어 있다.
set -euo pipefail

RHWP_VERSION="0.9.1"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/vendor/rhwp-studio"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/rhwp-build.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

SRC="${1:-}"
if [ -z "$SRC" ]; then
  echo "==> rhwp v$RHWP_VERSION 소스 받기(필요한 폴더만)"
  git clone --filter=blob:none --no-checkout --depth 1 --branch "v$RHWP_VERSION" \
    https://github.com/edwardkim/rhwp.git "$WORK/rhwp"
  (
    cd "$WORK/rhwp"
    git sparse-checkout init --no-cone
    printf '/*\n!/*/\n/src/\n/crates/\n/rhwp-studio/\n/rhwp-shared/\n/vendor/\n/assets/\n/data/\n/npm/\n/typescript/\n/licenses/\n/bindings/\n' \
      > .git/info/sparse-checkout
    git checkout "v$RHWP_VERSION"
  )
  SRC="$WORK/rhwp"
fi
[ -f "$SRC/rhwp-studio/package.json" ] || { echo "rhwp 소스가 아닙니다: $SRC" >&2; exit 1; }
grep -q "\"version\": \"$RHWP_VERSION\"" "$SRC/rhwp-studio/package.json" \
  || { echo "rhwp-studio 판이 $RHWP_VERSION 이 아닙니다" >&2; exit 1; }

if [ "${RHWP_USE_LOCAL_PKG:-0}" != "1" ]; then
  echo "==> @rhwp/core@$RHWP_VERSION (WASM) 받기"
  (cd "$WORK" && npm pack "@rhwp/core@$RHWP_VERSION" >/dev/null && tar -xzf "rhwp-core-$RHWP_VERSION.tgz")
  mkdir -p "$SRC/pkg"
  cp "$WORK/package/rhwp.js" "$WORK/package/rhwp.d.ts" "$WORK/package/rhwp_bg.wasm" \
     "$WORK/package/rhwp_bg.wasm.d.ts" "$SRC/pkg/"
fi

echo "==> studio 빌드"
(
  cd "$SRC/rhwp-studio"
  npm ci --ignore-scripts --no-audit --no-fund
  RHWP_WITHOUT_AI=1 RHWP_DISABLE_EXTERNAL_WEBFONTS=1 RHWP_WITHOUT_HWPCTRL=1 \
    npx vite build --base=/rhwp/
)
DIST="$SRC/rhwp-studio/dist"

echo "==> 정리(서비스 워커·견본 문서 지우기)"
rm -rf "$DIST/samples" "$DIST/sw.js" "$DIST/registerSW.js" "$DIST"/workbox-*.js "$DIST/manifest.webmanifest"
# index.html의 서비스 워커 등록·manifest 줄 빼기
python3 - "$DIST/index.html" <<'PY'
import re, sys
p = sys.argv[1]
s = open(p, encoding="utf-8").read()
s = re.sub(r'<link rel="manifest"[^>]*>', '', s)
s = re.sub(r'<script id="vite-plugin-pwa:register-sw"[^>]*></script>', '', s)
open(p, "w", encoding="utf-8").write(s)
PY
grep -q "registerSW" "$DIST/index.html" && { echo "서비스 워커 등록이 남았습니다" >&2; exit 1; }

rm -rf "$OUT"
mkdir -p "$(dirname "$OUT")"
cp -R "$DIST" "$OUT"
cp "$SRC/LICENSE" "$OUT/LICENSE.rhwp"
cat > "$OUT/VERSION.json" <<EOF
{"rhwp": "$RHWP_VERSION", "wasm": "@rhwp/core@$RHWP_VERSION", "flags": ["RHWP_WITHOUT_AI", "RHWP_DISABLE_EXTERNAL_WEBFONTS", "RHWP_WITHOUT_HWPCTRL"], "base": "/rhwp/"}
EOF
echo "==> 끝: $OUT ($(du -sh "$OUT" | cut -f1))"
