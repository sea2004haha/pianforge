param(
    [switch]$NoBrowser,
    [switch]$NoInstall,
    [int]$Port = 8765
)

# 原生命令（pip/python）可能向 stderr 写警告；PS 5.1 下不要把它们当作终止错误。
$ErrorActionPreference = "Continue"
Set-Location -LiteralPath $PSScriptRoot

$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (Test-Path -LiteralPath $venvPy) {
    $py = $venvPy
} else {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $cmd) {
        Write-Host "未找到 Python。请先安装 Python 3.10+ 并勾选 Add to PATH，或在本目录创建 .venv。" -ForegroundColor Red
        exit 1
    }
    $py = $cmd.Source
}

# 快速检查运行依赖（不触发模型加载）
& $py -W ignore -c "import fastapi, uvicorn, numpy, cv2, PIL, paddleocr, rembg, faster_whisper, edge_tts" 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    if ($NoInstall) {
        Write-Host ("缺少运行依赖。请先执行：" + $py + " -m pip install -r requirements.txt") -ForegroundColor Yellow
        exit 1
    }
    Write-Host "首次运行：正在安装 Python 依赖（可能耗时数分钟）……" -ForegroundColor Yellow
    & $py -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) {
        Write-Host "依赖安装失败，请检查网络和 pip 输出。" -ForegroundColor Red
        exit 1
    }
}

$env:PIANFORGE_PORT = "$Port"
$url = "http://127.0.0.1:$Port/"

if (-not $NoBrowser) {
    Start-Job -ScriptBlock {
        param($port, $url)
        for ($i = 0; $i -lt 160; $i++) {
            try {
                Invoke-WebRequest -Uri "http://127.0.0.1:$port/api/health" -UseBasicParsing -TimeoutSec 1 | Out-Null
                Start-Process $url
                break
            } catch {
                Start-Sleep -Milliseconds 500
            }
        }
    } -ArgumentList $Port, $url | Out-Null
}

Write-Host "片炉 PianForge 启动中：$url" -ForegroundColor Cyan
Write-Host "按 Ctrl+C 停止服务。首次拆解 / 配音可能需要下载或加载模型。" -ForegroundColor DarkGray
& $py server.py
