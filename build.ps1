# 一鍵建置 AGY-zh-TW.exe（Windows）
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

python -m pip install -r requirements.txt pyinstaller 2>&1 | Out-Host
python -m PyInstaller AGY-zh-TW.spec --noconfirm --clean

Write-Host ""
Write-Host "建置完成：dist\AGY-zh-TW.exe"
