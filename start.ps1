$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-Location -LiteralPath $PSScriptRoot

Write-Host '=================================================='
Write-Host '  KARDS Tools 2.0 · 账号控制台'
Write-Host '=================================================='
Write-Host ''

if (-not (Test-Path 'web\dist\index.html')) {
    Write-Host '[警告] 未找到前端构建产物 web\dist\index.html，WebUI 可能无法打开。' -ForegroundColor Yellow
}
if (-not (Test-Path 'bin\kards-afk-engine.exe')) {
    Write-Host '[警告] 未找到挂机引擎 bin\kards-afk-engine.exe，人机挂机功能将不可用。' -ForegroundColor Yellow
}

$extraPaths = @(
    (Join-Path $env:USERPROFILE '.local\bin'),
    (Join-Path $env:USERPROFILE '.cargo\bin')
)
foreach ($p in $extraPaths) {
    if ((Test-Path $p) -and ($env:PATH -notlike "*$p*")) {
        $env:PATH = "$p;$env:PATH"
    }
}

function Pause-OnExit([string]$Msg, [int]$Code = 1) {
    if ($Msg) { Write-Host $Msg -ForegroundColor Red }
    Read-Host '按回车键退出'
    exit $Code
}

$uvCmd = Get-Command uv -ErrorAction SilentlyContinue
if ($uvCmd) {
    Write-Host '[1/2] 检测到 uv，正在检查/安装 Python 与依赖环境...'
    & uv sync
    if ($LASTEXITCODE -ne 0) {
        Pause-OnExit '[错误] uv sync 失败，请检查网络连接或 Python 环境。' $LASTEXITCODE
    }
    Write-Host '[2/2] 正在启动 kards-tools...'
    & $uvCmd.Source run --no-sync python -m kards_tools.cli
    if ($LASTEXITCODE -ne 0) {
        Pause-OnExit "[提示] 程序异常退出，错误码: $LASTEXITCODE" $LASTEXITCODE
    }
    exit 0
}

Write-Host '[提示] 未检测到 uv，正在检查系统 Python (>= 3.11)...'
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if ($pyCmd) {
    & python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" 2>$null
    if ($LASTEXITCODE -eq 0) {
        Write-Host '[1/2] 检测到 Python 3.11+，正在准备虚拟环境并安装依赖...'
        $venvPy = '.venv\Scripts\python.exe'
        if (-not (Test-Path $venvPy)) {
            & python -m venv .venv
            if ($LASTEXITCODE -ne 0) {
                Pause-OnExit '[错误] 创建虚拟环境失败。' $LASTEXITCODE
            }
        }
        & $venvPy -m pip install -e . --no-warn-script-location
        if ($LASTEXITCODE -ne 0) {
            Pause-OnExit '[错误] 安装 Python 依赖失败，请检查网络连接。' $LASTEXITCODE
        }
        Write-Host '[2/2] 正在启动 kards-tools...'
        & $venvPy -m kards_tools.cli
        if ($LASTEXITCODE -ne 0) {
            Pause-OnExit "[提示] 程序异常退出，错误码: $LASTEXITCODE" $LASTEXITCODE
        }
        exit 0
    }
}

Write-Host '[提示] 未检测到 uv 或 Python 3.11+，正在尝试自动安装 uv...'
try {
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
} catch {
    Pause-OnExit "[错误] 自动安装 uv 失败: $_" 1
}

foreach ($p in $extraPaths) {
    if ((Test-Path $p) -and ($env:PATH -notlike "*$p*")) {
        $env:PATH = "$p;$env:PATH"
    }
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Pause-OnExit '[错误] 自动安装 uv 失败，请手动安装 uv (https://docs.astral.sh/uv/) 或 Python 3.11+ 后重试。' 1
}

Write-Host '[1/2] 正在通过 uv 安装 Python 3.11 与项目依赖...'
& uv sync
if ($LASTEXITCODE -ne 0) {
    Pause-OnExit '[错误] uv sync 失败，请检查网络连接。' $LASTEXITCODE
}
Write-Host '[2/2] 正在启动 kards-tools...'
& $uvCmd.Source run --no-sync python -m kards_tools.cli
if ($LASTEXITCODE -ne 0) {
    Pause-OnExit "[提示] 程序异常退出，错误码: $LASTEXITCODE" $LASTEXITCODE
}
