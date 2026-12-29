# ShotCraft launcher (Windows)
# 用法：右键「使用 PowerShell 运行」，或： .\start.ps1 -Root "D:\work\demo"
#
# 缺东西时会停下来问一句，你按 Y 它才动手，按回车就什么都不做。
# 装的东西只落在本项目内，不写系统目录、不改 PATH、不动注册表。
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
  Write-Host "  这台机器上没有 Python 3.10 以上版本。ShotCraft 跑在 Python 上，没有它起不来。" -ForegroundColor Yellow
  Write-Host "  （程序没法给自己装 Python，这一步只能你来。）" -ForegroundColor DarkGray
  Write-Host ""

  $wg = Get-Command winget -ErrorAction SilentlyContinue
  $did = $false
  if ($wg) {
    $ans = Read-Host "  要我用 winget 帮你装 Python 3.12 吗？会装进系统，途中可能弹 UAC 确认。[y/N]"
    if ($ans -match '^(y|yes|是)$') {
      Write-Host "  正在装…（要几分钟）" -ForegroundColor Gray
      & winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
      $did = $true
    }
  } else {
    Write-Host "  这台机器没有 winget（Win10 1809 以前的系统没有）。" -ForegroundColor DarkGray
  }

  if (-not $did) {
    Write-Host ""
    Write-Host "  那手动装，两种都行：" -ForegroundColor Gray
    Write-Host "      1) 去 https://www.python.org/downloads/ 下载，安装时勾上 Add python.exe to PATH" -ForegroundColor Cyan
    Write-Host "      2) 有 winget 的话：winget install -e --id Python.Python.3.12" -ForegroundColor Cyan
    Write-Host ""
    pause
    exit 1
  }

  Write-Host ""
  Write-Host "  装完了。但新装的 Python 要新开一个窗口才会进 PATH ——" -ForegroundColor Yellow
  Write-Host "  请把这个窗口关掉，重新右键运行本脚本。" -ForegroundColor Yellow
  Write-Host ""
  pause
  exit 0
}

if (-not $SkipDeps) {
  # 少了 FFmpeg 会在这里问一句，回车＝不装
  & $py -m shotcraft doctor --install
  if ($LASTEXITCODE -ne 0) {
    Write-Host ""
    Write-Host "  还差依赖，装完再跑本脚本。加 -SkipDeps 可以跳过检查（但出片会失败）。" -ForegroundColor Yellow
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
