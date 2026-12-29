# ShotCraft launcher (Windows)
# usage:  right-click -> Run with PowerShell,  or:  .\start.ps1 -Root "D:\work\demo"
param(
  [string]$Root = ".",
  [int]$Port = 8765
)
$ErrorActionPreference = "Stop"
$here = $PSScriptRoot

$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { Write-Host "python not found. install Python 3.10+ first." -ForegroundColor Red; pause; exit 1 }

$ff = (Get-Command ffmpeg -ErrorAction SilentlyContinue).Source
if (-not $ff) { Write-Host "ffmpeg not in PATH. set SHOTCRAFT_FFMPEG or install ffmpeg." -ForegroundColor Yellow }

$env:PYTHONPATH = $here
$env:PYTHONIOENCODING = "utf-8"

if (-not (Test-Path (Join-Path $Root "project.json"))) {
  Write-Host "no project.json under $Root" -ForegroundColor Yellow
  Write-Host "first run:  python -m shotcraft new <video.mp4> --root `"$Root`"" -ForegroundColor Yellow
}

Start-Job -ScriptBlock {
  param($u)
  Start-Sleep -Seconds 2
  Start-Process $u
} -ArgumentList "http://127.0.0.1:$Port/" | Out-Null

Write-Host "ShotCraft -> http://127.0.0.1:$Port/" -ForegroundColor Green
& $py -m shotcraft serve --root $Root --port $Port
