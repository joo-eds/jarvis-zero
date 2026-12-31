# JARVIS Zero — Windows Canonical Verification Pipeline (Phases 1-7)
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root

$PythonBin = $null
if (Test-Path ".venv\Scripts\python.exe") {
    $PythonBin = ".venv\Scripts\python.exe"
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $PythonBin = "python"
} else {
    throw "No Python executable found (.venv\Scripts\python.exe or python on PATH)."
}

Write-Host "=== [1/7] Zero-print() stdout audit across workers & skills ===" -ForegroundColor Cyan
$AuditCode = @'
import ast
from pathlib import Path
roots = [
    "workers/audio_wake", "workers/common", "workers/stt_parser",
    "workers/productivity", "workers/vision", "workers/web_oauth",
    "workers/knowledge", "workers/automation", "workers/devtools", "skills",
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
'@
$AuditCode | & $PythonBin -
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== [2/7] Python worker tests (pytest) ===" -ForegroundColor Cyan
& $PythonBin -m pytest workers\tests -v
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== [3/7] Frontend TypeScript typecheck ===" -ForegroundColor Cyan
npm run typecheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== [4/7] Frontend Vitest unit tests ===" -ForegroundColor Cyan
npm run test
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== [5/7] Frontend Vite production build ===" -ForegroundColor Cyan
npm run build
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "=== [6/7] Rust jarvis-core unit + supervisor integration tests ===" -ForegroundColor Cyan
if (Get-Command cargo -ErrorAction SilentlyContinue) {
    cargo test --manifest-path src-tauri\Cargo.toml -p jarvis-core -- --nocapture
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} else {
    Write-Warning "cargo/rustc not found on PATH; skipping jarvis-core tests. See docs/build-memory/DEFERRALS.md for environment deferral details."
}

Write-Host "=== [7/7] Tauri v2 desktop binary compile check ===" -ForegroundColor Cyan
if (Get-Command cargo -ErrorAction SilentlyContinue) {
    cargo check --manifest-path src-tauri\Cargo.toml
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} else {
    Write-Warning "cargo/rustc not found on PATH; skipping Tauri cargo check. See docs/build-memory/DEFERRALS.md for environment deferral details."
}

Write-Host "=== WINDOWS VERIFICATION PIPELINE COMPLETE ===" -ForegroundColor Green
