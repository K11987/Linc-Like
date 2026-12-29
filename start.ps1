# ShotCraft launcher (Windows)
# 用法：右键「使用 PowerShell 运行」，或： .\start.ps1 -Root "D:\work\demo"
# 首次运行会自动补依赖（FFmpeg 约 110MB，只下一次），之后完全离线。
param(
  [string]$Root = ".",
  [int]$Port = 8765,
  [switch]$SkipDeps
)
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot
$env:PYTHONPATH = $here
$env:PYTHONIOENCODING = "utf-8"

function Find-Python {
  foreach ($n in @("python", "python3", "py")) {
    $c = Get-Command $n -ErrorAction SilentlyContinue
    if ($c) {
      try {
        $v = & $c.Source -c "import sys;print(str(sys.version_info[0])+'.'+str(sys.version_info[1]))" 2>$null
        if ($v -and [version]$v -ge [version]"3.10") { return $c.Source }
      } catch {}
    }
  }
  return $null
}

$py = Find-Python
if (-not $py) {
  Write-Host ""
  Write-Host "  没有找到 Python 3.10 以上版本 —— ShotCraft 自己装不了 Python，需要你先装一次。" -ForegroundColor Red
  Write-Host ""
  Write-Host "  最快的方式，复制这一行到 PowerShell 里回车：" -ForegroundColor Yellow
  Write-Host "      winget install -e --id Python.Python.3.12" -ForegroundColor Cyan
  Write-Host ""
  Write-Host "  或者去 https://www.python.org/downloads/ 下载，安装时勾上 Add python.exe to PATH。" -ForegroundColor Gray
  Write-Host "  装完重开一个窗口再跑本脚本。" -ForegroundColor Gray
  Write-Host ""
  pause
  exit 1
}

if (-not $SkipDeps) {
  & $py -m shotcraft doctor
  if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "  上面写着缺什么、怎么装。装完重跑本脚本就行。" -ForegroundColor Yellow
    Write-Host "  不想现在装也可以，加 -SkipDeps 跳过检查，但出片会失败。" -ForegroundColor Gray
    pause
    exit 1
  }
}

if (-not (Test-Path (Join-Path $Root "project.json"))) {
  Write-Host ""
  Write-Host "  $Root 下面还没有工程文件（project.json）。" -ForegroundColor Yellow
  Write-Host "  先用一条视频建工程，例如：" -ForegroundColor Gray
  Write-Host "      python -m shotcraft new `"D:\素材\原片.mp4`" --root `"$Root`"" -ForegroundColor Cyan
  Write-Host ""
}

Start-Job -ScriptBlock {
  param($u)
  Start-Sleep -Seconds 2
  Start-Process $u
} -ArgumentList "http://127.0.0.1:$Port/" | Out-Null

Write-Host ""
Write-Host "  ShotCraft 已启动 -> http://127.0.0.1:$Port/" -ForegroundColor Green
Write-Host "  关掉这个窗口就停止服务。" -ForegroundColor Gray
Write-Host ""
& $py -m shotcraft serve --root $Root --port $Port
