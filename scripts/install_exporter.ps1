# 내보내기 도구 설치 (윈도우, PowerShell 5.1 이상): kordoc(버전 고정, OCR 등 선택 의존 제외) + PDF 인쇄용 Chromium.
# install.ps1이 부른다. 따로 실행해도 된다. 다시 실행해도 안전하다.
#   powershell -ExecutionPolicy Bypass -File scripts\install_exporter.ps1 [-NoBrowser]
#   -NoBrowser  Chromium 받기를 건너뛴다(설치된 Chrome·Edge가 있으면 PDF는 그것으로 찍는다)
# 전역 kordoc은 쓰지 않는다(docs/stage2-design.md 5-3). Node가 없으면 설치 방법을 알리고 멈춘다.
param(
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$Root         = Split-Path -Parent $PSScriptRoot
$ExporterNode = Join-Path $Root 'backend\app\exporter\node'
$VPy          = Join-Path $Root 'backend\.venv\Scripts\python.exe'

function Say([string]$msg)  { Write-Host ''; Write-Host "==> $msg" }
function Fail([string]$msg) { Write-Host ''; Write-Host "[중단] $msg" -ForegroundColor Red; exit 1 }

Say '내보내기 도구: Node 20 이상 확인'
$Npm = Get-Command 'npm.cmd' -ErrorAction SilentlyContinue
if ($null -eq $Npm) { $Npm = Get-Command 'npm' -ErrorAction SilentlyContinue }
$Node = Get-Command 'node' -ErrorAction SilentlyContinue
if ($null -eq $Node -or $null -eq $Npm) {
    Fail ("Node.js(npm 포함)가 없습니다.`n" +
          "  https://nodejs.org/ 에서 LTS 버전(20 이상)을 설치하세요.`n" +
          "  설치한 뒤 새 PowerShell 창에서 이 스크립트를 다시 실행하세요.")
}
$nodeMajor = [int](& $Node.Source -p 'process.versions.node.split(".")[0]')
if ($nodeMajor -lt 20) {
    Fail ("Node 버전이 낮습니다(" + (& $Node.Source --version) + "). 20 이상으로 올린 뒤 다시 실행하세요.")
}

Say "내보내기 도구: kordoc 설치 ($ExporterNode)"
Push-Location -LiteralPath $ExporterNode
try {
    if (Test-Path -LiteralPath (Join-Path $ExporterNode 'package-lock.json')) {
        & $Npm.Source ci --omit=optional --no-audit --no-fund
    } else {
        & $Npm.Source install --omit=optional --no-audit --no-fund
    }
    if ($LASTEXITCODE -ne 0) { Fail "kordoc 설치 실패 (종료 코드 $LASTEXITCODE)" }
    $want = (& $Node.Source -p 'require("./package.json").dependencies.kordoc').Trim()
    $got  = (& $Node.Source 'node_modules\kordoc\dist\cli.js' --version).Trim()
    if ($want -ne $got) { Fail "kordoc 버전이 고정값과 다릅니다(고정 $want, 설치 $got)." }
    Write-Host "    kordoc $got"
} finally {
    Pop-Location
}

if (-not $NoBrowser) {
    Say '내보내기 도구: PDF 인쇄용 Chromium'
    if (Test-Path -LiteralPath $VPy) {
        & $VPy -m playwright install chromium
        if ($LASTEXITCODE -ne 0) {
            Write-Host '    [알림] Chromium을 받지 못했습니다. HWPX는 만들 수 있고, 설치된 Chrome·Edge가 있으면 PDF도 그것으로 찍습니다.'
        }
    } else {
        Write-Host '    [알림] 백엔드 가상환경이 없어 Chromium 받기를 건너뜁니다(install.ps1을 먼저 실행하세요).'
    }
}

Say '내보내기 도구 설치 완료'
exit 0
