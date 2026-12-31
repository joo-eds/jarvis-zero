#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "=== [1/6] Python audio_wake worker tests (pytest) ==="
.venv/bin/pytest workers/tests -v

echo "=== [2/6] Frontend TypeScript typecheck ==="
npm run typecheck

echo "=== [3/6] Frontend Vitest unit tests ==="
npm run test

echo "=== [4/6] Frontend Vite production build ==="
npm run build

echo "=== [5/6] Rust jarvis-core unit + supervisor integration tests ==="
cargo test --manifest-path src-tauri/Cargo.toml -p jarvis-core -- --nocapture

echo "=== [6/6] Tauri v2 desktop binary compile check ==="
cargo check --manifest-path src-tauri/Cargo.toml

echo "=== ALL PHASE 1 VERIFICATION CHECKS PASSED ==="
