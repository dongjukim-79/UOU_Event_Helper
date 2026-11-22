# 행사도우미 설치 (윈도우, PowerShell 5.1 이상). 다시 실행해도 안전하다.
#
# 실행 정책 때문에 막히면 아래 둘 중 하나로 실행한다(이 창에서만 적용, 시스템 설정은 바뀌지 않음).
#   powershell -ExecutionPolicy Bypass -File scripts\install.ps1
#   또는: Set-ExecutionPolicy -Scope Process Bypass  후  .\scripts\install.ps1
#
# 옵션: -Dev    시험 도구(pytest 등)까지 설치
#       -NoMcp  Claude 데스크톱 연결 다리([mcp])를 설치하지 않음(기본은 설치를 시도하고, 실패해도 앱 설치는 계속)
param(
    [switch]$Dev,
    [switch]$NoMcp
)

$ErrorActionPreference = 'Stop'
# 한글 출력이 깨지지 않게
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$Root     = Split-Path -Parent $PSScriptRoot
$Backend  = Join-Path $Root 'backend'
$Frontend = Join-Path $Root 'frontend'
$Venv     = Join-Path $Backend '.venv'
$VPy      = Join-Path $Venv 'Scripts\python.exe'

function Say([string]$msg)  { Write-Host ''; Write-Host "==> $msg" }
function Fail([string]$msg) { Write-Host ''; Write-Host "[중단] $msg" -ForegroundColor Red; exit 1 }

# 실행 파일과 인자 목록이 3.11 이상 파이썬인지. 스토어 바로가기 등은 실패로 본다.
function Test-Python([string]$exe, [string[]]$pre) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { return $false }
        $args2 = @($pre) + @('-c', 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)')
        & $exe @args2 *> $null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    } finally {
        $ErrorActionPreference = $old
    }
}

function Invoke-Checked([string]$exe, [string[]]$argv, [string]$what) {
    & $exe @argv
    if ($LASTEXITCODE -ne 0) { Fail "$what 실패 (종료 코드 $LASTEXITCODE)" }
}

# ---- 1. Python 3.11 이상 찾기 (자동 설치는 하지 않는다) ----------------------
Say 'Python 3.11 이상 확인'
$candidates = @(
    @{ exe = 'py';      pre = @('-3.13') },
    @{ exe = 'py';      pre = @('-3.12') },
    @{ exe = 'py';      pre = @('-3.11') },
    @{ exe = 'python';  pre = @() },
    @{ exe = 'python3'; pre = @() }
)
$Py = $null
foreach ($c in $candidates) {
    if (Test-Python $c.exe $c.pre) { $Py = $c; break }
}
if ($null -eq $Py) {
    Fail ("Python 3.11 이상이 없습니다.`n" +
          "  https://www.python.org/downloads/windows/ 에서 설치하세요(설치 화면에서 'Add python.exe to PATH' 체크).`n" +
          "  설치한 뒤 새 PowerShell 창에서 이 스크립트를 다시 실행하세요.")
}
$verArgs = @($Py.pre) + @('--version')
Write-Host ('    ' + (& $Py.exe @verArgs))

# ---- 2. Node 20 이상 확인 -----------------------------------------------------
Say 'Node 20 이상 확인'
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
Write-Host ('    node ' + (& $Node.Source --version))

# ---- 3. 가상환경 (이미 있으면 그대로 쓴다) -----------------------------------
Say "백엔드 가상환경 준비 ($Venv)"
if ((Test-Path -LiteralPath $VPy) -and (Test-Python $VPy @())) {
    Write-Host '    기존 가상환경을 씁니다.'
} else {
    if (Test-Path -LiteralPath $Venv) {
        # 깨졌거나 버전이 낮은 가상환경은 새로 만든다
        Write-Host '    기존 가상환경이 쓸 수 없는 상태라 다시 만듭니다.'
        Remove-Item -LiteralPath $Venv -Recurse -Force
    }
    Invoke-Checked $Py.exe (@($Py.pre) + @('-m', 'venv', $Venv)) '가상환경 만들기'
}

Say '백엔드 패키지 설치'
Invoke-Checked $VPy @('-m', 'pip', 'install', '--upgrade', 'pip', '--quiet') 'pip 업그레이드'
if ($Dev) {
    Invoke-Checked $VPy @('-m', 'pip', 'install', '-e', "${Backend}[dev]") '백엔드 설치'
} else {
    Invoke-Checked $VPy @('-m', 'pip', 'install', '-e', $Backend) '백엔드 설치'
}

# ---- 3-0. Claude 데스크톱 연결 다리(선택, [mcp]) — 실패해도 앱 설치는 계속한다 --------
if (-not $NoMcp) {
    Say 'Claude 데스크톱 연결 다리 설치 (선택)'
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $VPy -m pip install -e "${Backend}[mcp]"
        $mcpOk = ($LASTEXITCODE -eq 0)
    } catch {
        $mcpOk = $false
    } finally {
        $ErrorActionPreference = $old
    }
    if ($mcpOk) {
        Write-Host '    연결 다리를 설치했습니다.'
    } else {
        Write-Host '    [알림] 연결 다리를 설치하지 못했습니다. 앱은 그대로 쓸 수 있습니다.'
        Write-Host '    Claude 데스크톱 연결이 필요하면 나중에 이 한 줄을 실행하세요:'
        Write-Host ('      & "' + $VPy + '" -m pip install -e "' + $Backend + '[mcp]"')
    }
}

# ---- 3-1. 내보내기 도구(kordoc 고정 설치 + PDF용 Chromium) --------------------
& (Join-Path $PSScriptRoot 'install_exporter.ps1')
if ($LASTEXITCODE -ne 0) { Fail "내보내기 도구 설치 실패 (종료 코드 $LASTEXITCODE)" }

# ---- 4. 프런트 빌드 -----------------------------------------------------------
if (Test-Path -LiteralPath (Join-Path $Frontend 'package.json')) {
    Push-Location -LiteralPath $Frontend
    try {
        Say '프런트 패키지 설치'
        if (Test-Path -LiteralPath (Join-Path $Frontend 'package-lock.json')) {
            Invoke-Checked $Npm.Source @('ci') 'npm ci'
        } else {
            Invoke-Checked $Npm.Source @('install') 'npm install'
        }
        Say '프런트 빌드'
        Invoke-Checked $Npm.Source @('run', 'build') 'npm run build'
    } finally {
        Pop-Location
    }
} else {
    Write-Host ''
    Write-Host '[알림] frontend\package.json 이 없어 프런트 빌드를 건너뜁니다.'
}

# ---- 5. 커밋 전 개인정보 형태 검사 훅 (저장소 사본일 때만) --------------------
# git이 stderr에 쓰는 안내가 'Stop'에서 오류로 바뀌지 않게 이 구간만 Continue로 둔다.
$Git = Get-Command git -ErrorAction SilentlyContinue
if ($Git) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Git.Source -C $Root rev-parse --is-inside-work-tree *> $null
        if ($LASTEXITCODE -eq 0) {
            Say '커밋 전 개인정보 형태 검사 훅 연결'
            $CurHooks = & $Git.Source -C $Root config --local --get core.hooksPath 2> $null
            if (-not $CurHooks -or $CurHooks -eq '.githooks') {
                & $Git.Source -C $Root config --local core.hooksPath .githooks
                Write-Host '    core.hooksPath = .githooks'
            } else {
                Write-Host "    [알림] core.hooksPath가 이미 '$CurHooks'로 잡혀 있어 바꾸지 않습니다."
            }
        }
    } finally {
        $ErrorActionPreference = $old
        $global:LASTEXITCODE = 0
    }
}

Say '설치 완료'
Write-Host '    실행: powershell -ExecutionPolicy Bypass -File scripts\run.ps1'
