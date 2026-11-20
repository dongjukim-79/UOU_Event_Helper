# 행사도우미 실행 (윈도우, PowerShell 5.1 이상). 먼저 scripts\install.ps1 을 실행해 두어야 한다.
#
# 실행 정책 때문에 막히면:
#   powershell -ExecutionPolicy Bypass -File scripts\run.ps1
#   또는: Set-ExecutionPolicy -Scope Process Bypass  후  .\scripts\run.ps1

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$Root    = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root 'backend'
$VPy     = Join-Path $Backend '.venv\Scripts\python.exe'

if (-not (Test-Path -LiteralPath $VPy)) {
    Write-Host "[중단] 가상환경이 없습니다. 먼저 scripts\install.ps1 을 실행하세요." -ForegroundColor Red
    exit 1
}

$dist = Join-Path $Root 'frontend\dist\index.html'
if (-not (Test-Path -LiteralPath $dist) -and $env:UOU_EVENT_HELPER_DEV -ne '1') {
    Write-Host "[알림] 빌드된 화면(frontend\dist)이 없습니다. scripts\install.ps1 을 다시 실행하세요." -ForegroundColor Yellow
}

# 작업 폴더를 backend 로 두어야 app 패키지를 찾는다
Push-Location -LiteralPath $Backend
try {
    & $VPy -c 'from app.main import run; run()'
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $code
