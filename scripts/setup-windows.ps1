# JARVIS Zero — Windows 10/11 Setup Script (Phases 1-7)
# Run in PowerShell from the repo root.
$ErrorActionPreference = "Stop"

Write-Host "=== [1/4] Checking prerequisites ===" -ForegroundColor Cyan
foreach ($cmd in @("python", "node", "npm")) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        throw "Missing required tool: $cmd. Install it before continuing."
    }
}
if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    Write-Warning "cargo (Rust toolchain) not found. Python & frontend will work; Rust/Tauri build requires Rustup + MSVC Build Tools."
}

Write-Host "=== [2/4] Creating Python venv & installing Phase 1-7 Windows deps ===" -ForegroundColor Cyan
if (-not (Test-Path ".venv")) {
    python -m venv .venv
}
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r workers\requirements-windows.txt pytest

Write-Host "=== [3/4] Installing frontend dependencies ===" -ForegroundColor Cyan
npm install

Write-Host "=== [4/4] Running verification smoke tests ===" -ForegroundColor Cyan
.\scripts\verify-windows.ps1

Write-Host "Setup selesai! Jalankan 'scripts\build-windows.ps1' untuk build aplikasi desktop." -ForegroundColor Green
