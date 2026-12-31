# JARVIS Zero — Windows 10/11 Release Build Script (Tauri v2 + WebView2)
$ErrorActionPreference = "Stop"

Write-Host "=== [1/3] Building frontend bundle ===" -ForegroundColor Cyan
npm run typecheck
npm run test
npm run build

Write-Host "=== [2/3] Testing jarvis-core ===" -ForegroundColor Cyan
cargo test --manifest-path src-tauri\Cargo.toml -p jarvis-core

Write-Host "=== [3/3] Building Tauri v2 desktop binary & NSIS installer ===" -ForegroundColor Cyan
npx tauri build

Write-Host "Build selesai! Output berada di src-tauri\target\release\ dan bundle\nsis\." -ForegroundColor Green
