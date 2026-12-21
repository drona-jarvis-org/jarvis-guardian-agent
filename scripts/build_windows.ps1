# =============================================================================
# Jarvis Guardian — Windows build + upload  (run this ON the Windows box)
# =============================================================================
# Prereqs on the box: Python 3.11+ (with pip) and this repo copied over.
#
# Usage (from the repo root, in PowerShell):
#   .\scripts\build_windows.ps1 -Server "https://your-jarvis-server" -ApiKey "jgk_..." -Version "2.0.0"
#
#   -Server / -ApiKey are optional: if given, the built .exe is uploaded to the
#   server's /api/v1/install/upload (os=windows). The ApiKey must be an ADMIN
#   api-key (Dashboard - Users, or `jarvis-guardian --login` as an admin then
#   copy the key from ~/.jarvis_guardian/config.json). Omit them to just build.
# =============================================================================
param(
  [string]$Server  = "",
  [string]$ApiKey  = "",
  [string]$Version = "2.0.0"
)
$ErrorActionPreference = "Stop"

# repo root = parent of this script's folder
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
Write-Host "Building Jarvis Guardian for Windows in $Root"

Write-Host "Installing build dependencies..."
python -m pip install --upgrade pip | Out-Null
python -m pip install --upgrade pyinstaller pystray pillow requests urllib3 psutil | Out-Null

# Clean previous build artifacts
Remove-Item -Recurse -Force build, dist, *.spec -ErrorAction SilentlyContinue

Write-Host "Running PyInstaller..."
pyinstaller --name jarvis-guardian --onefile --console --clean --noconfirm `
  --hidden-import jarvis_guardian `
  --hidden-import jarvis_guardian.__main__ `
  --hidden-import jarvis_guardian.cli `
  --hidden-import jarvis_guardian.cli.main `
  --hidden-import jarvis_guardian.cli.cursor_hook `
  --hidden-import jarvis_guardian.cli.claude_hook `
  --hidden-import jarvis_guardian.cli.codex_hook `
  --hidden-import jarvis_guardian.cli._tray `
  --hidden-import jarvis_guardian.cli._pii `
  --hidden-import jarvis_guardian.cli._urlguard `
  --collect-all jarvis_guardian `
  --collect-all pystray `
  --collect-all PIL `
  --collect-all requests `
  --collect-all urllib3 `
  --collect-all psutil `
  --hidden-import ssl --hidden-import _ssl `
  --hidden-import http.client --hidden-import urllib.request --hidden-import urllib.parse `
  --hidden-import json --hidden-import webbrowser --hidden-import ctypes `
  --paths . `
  "jarvis_guardian\cli\main.py"

$Exe = Join-Path $Root "dist\jarvis-guardian.exe"
if (-not (Test-Path $Exe)) { throw "Build failed - $Exe not found" }
Write-Host "Built: $Exe"
& $Exe --version

if ($Server -and $ApiKey) {
  Write-Host "Uploading to $Server (os=windows, version=$Version)..."
  curl.exe -s -X POST "$Server/api/v1/install/upload" `
    -H "X-API-Key: $ApiKey" `
    -F "os=windows" -F "version=$Version" `
    -F "file=@$Exe;filename=jarvis-guardian.exe"
  Write-Host ""
  Write-Host "Uploaded. Verify on the download page: $Server/download"
} else {
  Write-Host "Skipped upload (no -Server/-ApiKey). To publish it:"
  Write-Host "  curl.exe -s -X POST `"$Server/api/v1/install/upload`" -H `"X-API-Key: <admin key>`" -F `"os=windows`" -F `"version=$Version`" -F `"file=@$Exe;filename=jarvis-guardian.exe`""
}
