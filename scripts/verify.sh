#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PYTHON_BIN=""
if [[ -x ".venv/bin/python" ]]; then
  PYTHON_BIN=".venv/bin/python"
elif [[ -x ".venv/Scripts/python.exe" ]]; then
  PYTHON_BIN=".venv/Scripts/python.exe"
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN="python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python3"
else
  echo "ERROR: No Python executable found (.venv or PATH)" >&2
  exit 1
fi

echo "=== [1/7] Zero-print() stdout audit across workers & skills ==="
"$PYTHON_BIN" - <<'PY'
import ast
from pathlib import Path

roots = [
    "workers/audio_wake",
    "workers/common",
    "workers/stt_parser",
    "workers/productivity",
    "workers/vision",
    "workers/web_oauth",
    "workers/knowledge",
    "workers/automation",
    "workers/devtools",
    "skills",
]
violations = []
for root in roots:
    p = Path(root)
    if not p.exists():
        continue
    for py_file in p.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                violations.append(f"{py_file}:{node.lineno}")
if violations:
    raise SystemExit("Found stdout print() in runtime: " + ", ".join(violations))
print("Zero stdout print() calls verified.")
PY

echo "=== [2/7] Python worker tests (pytest) ==="
"$PYTHON_BIN" -m pytest workers/tests -v

echo "=== [3/7] Frontend TypeScript typecheck ==="
npm run typecheck

echo "=== [4/7] Frontend Vitest unit tests ==="
npm run test

echo "=== [5/7] Frontend Vite production build ==="
npm run build

echo "=== [6/7] Rust jarvis-core unit + supervisor integration tests ==="
if command -v cargo >/dev/null 2>&1; then
  cargo test --manifest-path src-tauri/Cargo.toml -p jarvis-core -- --nocapture
else
  echo "WARN: cargo not found on PATH; skipping Rust tests (see docs/build-memory/DEFERRALS.md)"
fi

echo "=== [7/7] Tauri v2 desktop binary compile check ==="
if command -v cargo >/dev/null 2>&1; then
  cargo check --manifest-path src-tauri/Cargo.toml
else
  echo "WARN: cargo not found on PATH; skipping Tauri check (see docs/build-memory/DEFERRALS.md)"
fi

echo "=== VERIFICATION PIPELINE COMPLETE ==="
