# JARVIS Zero — Windows 10/11 Setup Script (Phase 1)
# Run in PowerShell from the repo root.
$ErrorActionPreference = "Stop"

Write-Host "=== [1/4] Checking prerequisites ===" -ForegroundColor Cyan
foreach ($cmd in @("python", "node", "npm", "cargo")) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        throw "Missing required tool: $cmd. Install it before continuing."
    }
}

Write-Host "=== [2/4] Creating Python venv & installing Windows audio deps ===" -ForegroundColor Cyan
if (-not (Test-Path ".venv")) {
    python -m venv .venv
}
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r workers\requirements-windows.txt pytest

Write-Host "=== [3/4] Installing frontend dependencies ===" -ForegroundColor Cyan
npm install

Write-Host "=== [4/4] Running smoke tests ===" -ForegroundColor Cyan
.\.venv\Scripts\pytest.exe workers\tests -v
npm run typecheck
npm run test

Write-Host "Setup selesai! Jalankan 'scripts\build-windows.ps1' untuk build aplikasi desktop." -ForegroundColor Green
