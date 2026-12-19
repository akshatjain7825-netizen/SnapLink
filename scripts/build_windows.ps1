$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

.\.venv\Scripts\python.exe .\windows\packaging\generate_icon.py
.\.venv\Scripts\pyinstaller.exe --clean --noconfirm .\windows\packaging\SnapLink.spec

Write-Host "`nBuild complete: $RootDir\dist\SnapLink\SnapLink.exe"
