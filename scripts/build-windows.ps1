# JARVIS Zero — Windows 10/11 Release Build Script (Tauri v2 + WebView2, Phases 1-7)
$ErrorActionPreference = "Stop"

Write-Host "=== [1/4] Running Python worker & zero-print verification ===" -ForegroundColor Cyan
if (Test-Path ".venv\Scripts\python.exe") {
    .\.venv\Scripts\python.exe -m pytest workers\tests -v
} else {
    python -m pytest workers\tests -v
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== [2/4] Building frontend bundle ===" -ForegroundColor Cyan
npm run typecheck
npm run test
npm run build

Write-Host "=== [3/4] Testing jarvis-core ===" -ForegroundColor Cyan
if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    throw "Missing required tool: cargo. Install Rustup + MSVC Build Tools before building Tauri release."
}
cargo test --manifest-path src-tauri\Cargo.toml -p jarvis-core

Write-Host "=== [4/4] Building Tauri v2 desktop binary & NSIS installer ===" -ForegroundColor Cyan
npx tauri build

Write-Host "Build selesai! Output berada di src-tauri\target\release\ dan bundle\nsis\." -ForegroundColor Green
