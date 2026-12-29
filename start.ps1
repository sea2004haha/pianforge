param(
    [switch]$NoBrowser,
    [switch]$NoInstall,
    [switch]$NoModels,
    [switch]$Check,
    [switch]$InstallOnly,
    [int]$Port = 8765,
    [string]$IndexUrl = ""
)

# 原生命令（pip/python）可能向 stderr 写警告；PS 5.1 下不要把它们当作终止错误。
$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
try { $OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
Set-Location -LiteralPath $PSScriptRoot

function Test-Python311([string]$Exe, [string[]]$Prefix) {
    $args = @()
    if ($Prefix.Count -gt 0) { $args += $Prefix }
    $args += @("-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)")
    & $Exe @args 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
}

# 1) 已有虚拟环境优先；2) 否则用 py 启动器挑选 3.11+；3) 最后尝试 PATH 里的 python。
$py = $null
$pyArgs = @()
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (Test-Path -LiteralPath $venvPy) {
    $py = $venvPy
} else {
    $pyCmd = Get-Command py -ErrorAction SilentlyContinue
    if ($pyCmd) {
        foreach ($ver in @("3.13", "3.12", "3.11")) {
            if (Test-Python311 $pyCmd.Source @("-$ver")) {
                $py = $pyCmd.Source
                $pyArgs = @("-$ver")
                break
            }
        }
    }
    if (-not $py) {
        $cmd = Get-Command python -ErrorAction SilentlyContinue
        if ($cmd -and (Test-Python311 $cmd.Source @())) {
            $py = $cmd.Source
        }
    }
}

if (-not $py) {
    Write-Host "未找到 Python 3.11+。片炉需要 Python 3.11 或更高版本（推荐 3.12）。" -ForegroundColor Red
    Write-Host "  · 从 https://www.python.org/downloads/ 安装 Python 3.12（勾选 Add python.exe to PATH），或运行：winget install -e --id Python.Python.3.12" -ForegroundColor Yellow
    Write-Host "  · 如果本目录已有旧版 .venv，请删除该目录后重新运行。" -ForegroundColor Yellow
    exit 1
}

$bootArgs = @("scripts/bootstrap.py", "--port", "$Port")
if ($NoBrowser) { $bootArgs += "--no-browser" }
if ($NoInstall) { $bootArgs += "--no-install" }
if ($NoModels) { $bootArgs += "--no-models" }
if ($Check) { $bootArgs += "--check" }
if ($InstallOnly) { $bootArgs += "--install-only" }
if ($IndexUrl -ne "") { $bootArgs += @("--index-url", $IndexUrl) }
$allArgs = $pyArgs + $bootArgs

Write-Host "片炉 PianForge · 检查并准备本地运行环境…" -ForegroundColor Cyan
& $py @allArgs
exit $LASTEXITCODE
