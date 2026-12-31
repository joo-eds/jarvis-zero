# AGENTS.md — Canonical Guide for AI & Agentic Contributors

> **Read this file FIRST** before modifying any file in this repository.  
> Every human and autonomous agent (Antigravity, Claude Code, Codex, Cursor, Goose, Devin) MUST obey the invariants, boundaries, and verification gates documented here.

---

## 1. Project Identity & Hard Invariants

**JARVIS Zero** is a **Windows 10/11 desktop assistant** built with **Tauri v2 (Rust + WebView2)** + **isolated Python skill workers** and an **Iron Man Holo** HUD.

### Non-Negotiable Constraints (Never Violate)
1. **ZERO LLM & ZERO AI API KEY:** Never introduce OpenAI, Anthropic, Gemini, Groq, Ollama, or any generative LLM dependency. Intelligence comes strictly from deterministic pipelines: DSP/MFCC, Faster-Whisper INT8 offline STT, Silero VAD, 3-layer parser (`Regex` → `rapidfuzz` → `TF-IDF + Logistic Regression`), local SQLite FTS5, and classic statistical/text analysis.
2. **Offline-First Core:** All core capabilities (double-clap wake, STT, notes, reminders, clipboard, screenshot, Vault, OCR, QR, `.docx`, auto-type, local analytics) MUST work 100% offline. Network is only used when an explicit web/Google/Spotify command is invoked.
3. **Pure NDJSON Stdout on Workers:** Python workers communicate over `stdin`/`stdout` using line-delimited JSON-RPC 2.0. **NEVER use `print()` to `stdout`** anywhere inside `workers/`; log strictly to `stderr` via `workers.common.rpc.log_stderr`.
4. **Capture `prev_hwnd` Before HUD Focus Steal:** Because the HUD takes keyboard focus on summon (Q46), `src-tauri/src/commands.rs` MUST capture `capture_foreground_hwnd()` **before** showing/focusing the window so Phase 3 Auto-Type (`SendInput`) can restore focus cleanly.
5. **Anti-Slop UI Rules:** Vanilla TypeScript + Vanilla CSS only (no Tailwind, no React/Vue bloat). No purple/indigo radial gradients, no raw emojis as UI icons (use `src/components/icons.ts` 1.65px inline SVGs), max 2 fonts (`Space Grotesk` + `JetBrains Mono` with `tabular-nums`), full 8-state buttons, `0ms` high-frequency transitions, `140ms cubic-bezier(0.23, 1, 0.32, 1)` standard transitions, `:active scale(0.97)`, and `requestAnimationFrame` auto-stop when hidden.
6. **Honest Telemetry & Honest Status:** Never fabricate vanity stats, fake GPU metrics, or pretend unimplemented workers are running. Missing hardware sensors return `null` (`N/A` in UI); unbuilt workers report `WorkerState::Planned`.
7. **Evidence Before Completion Claims:** Never claim a ticket or phase is done without running `./scripts/verify.sh` fresh and inspecting the actual output.

---

## 2. Repository Map

```text
jarvis-zero/
├── AGENTS.md                         # This file (rules & entry point for agents)
├── PRD.md                            # Locked product requirements (Q1–Q70, MVP vs Max)
├── ARCHITECTURE.md                   # Deep system design, IPC contracts, DB & audio specs
├── WORKFLOW.md                       # TDD, 2-pass self-review, Anti-Slop 7-Axis gate
├── ROADMAP.md                        # 4-Phase systematic ticket plan (T1–T24)
├── README.md                         # Quickstart for Linux dev & Windows 10/11 build
├── docs/
│   ├── BLUEPRINT.md                  # Full 70-decision master blueprint from /grill-me
│   └── build-memory/
│       ├── BUILD_INDEX.md            # Live ledger of phases, tickets, and verify snapshots
│       ├── ARCHITECTURE_DECISIONS.md # ADRs (ADR-001 through ADR-007+)
│       ├── COVERAGE_MATRIX.csv       # Traceability matrix Q1–Q70 -> files & status
│       └── DEFERRALS.md              # Explicit Linux-VM vs Windows-hardware verification gaps
├── src-tauri/
│   ├── Cargo.toml                    # Cargo workspace (desktop binary + jarvis-core)
│   ├── tauri.conf.json               # Transparent always-on-top HUD window (hidden at boot)
│   ├── src/{main.rs,commands.rs}     # Tray (green/cyan/gray), hotkey, IPC bridge
│   └── crates/jarvis-core/           # Pure Rust core library (unit + supervisor tests)
├── workers/
│   ├── common/{paths.py,rpc.py}      # Cross-platform paths & NDJSON JSON-RPC 2.0 server
│   ├── audio_wake/                   # Phase 1: DSP, 13-dim MFCC, double-clap, 3-step trainer
│   └── tests/                        # Pytest TDD & subprocess integration suites
├── src/                              # Vanilla TS/CSS Iron Man Holo HUD
│   ├── state/store.ts                # HUD state machine (standby/listening/processing/confirming/stay_idle)
│   ├── bridge/jarvisBridge.ts        # Dual-mode bridge (Tauri IPC or dev_bridge.py WS/HTTP)
│   ├── components/                   # ArcVisualizer, Deck, ClapWizard, Workers, Settings, Toasts
│   └── styles/{tokens.css,hud.css}   # Aerospace obsidian-navy cyan tokens & chamfer geometry
├── scripts/
│   ├── verify.sh                     # Canonical 6-step mechanical verification script
│   ├── dev_bridge.py                 # FastAPI + WebSocket bridge for live browser HUD testing
│   ├── setup-windows.ps1             # Windows 10/11 dependency setup
│   └── build-windows.ps1             # Windows 10/11 Tauri v2 release + NSIS build
└── .github/workflows/ci.yml          # Automated CI checks
```

---

## 3. Mandatory Reading Order for New Agent Sessions

When starting work on a new ticket (e.g., Phase 2 Ticket `T7`):
1. Read `docs/build-memory/BUILD_INDEX.md` to see the latest completed ticket and verification snapshot.
2. Read `ROADMAP.md` for the exact ticket scope, dependencies, and done criteria.
3. Read `ARCHITECTURE.md` and `docs/build-memory/ARCHITECTURE_DECISIONS.md` to honor IPC contracts, storage schemas, and thread/focus invariants.
4. Read `WORKFLOW.md` for the TDD, Anti-Slop 7-Axis Gate, and 2-Pass Self-Review procedure.
5. Check `docs/build-memory/DEFERRALS.md` before assuming any OS/hardware feature is available on Linux CI.

---

## 4. Canonical Commands

| Purpose | Command |
| :--- | :--- |
| **Full mechanical verification (REQUIRED before any commit/PR)** | `./scripts/verify.sh` |
| Python worker tests only | `.venv/bin/pytest workers/tests -v` |
| Rust core + supervisor integration tests | `cargo test --manifest-path src-tauri/Cargo.toml -p jarvis-core -- --nocapture` |
| Tauri desktop compile check | `cargo check --manifest-path src-tauri/Cargo.toml` |
| Frontend typecheck + Vitest + production bundle | `npm run typecheck && npm run test && npm run build` |
| Live browser preview with real Python worker | `JARVIS_AUDIO_HEADLESS=1 .venv/bin/python scripts/dev_bridge.py` + `npm run dev` |
| Windows 10/11 release build | `.\scripts\setup-windows.ps1` then `.\scripts\build-windows.ps1` |

---

## 5. Build-Memory Update Discipline

After finishing any ticket, you MUST update:
- `docs/build-memory/BUILD_INDEX.md` (ticket status + exact fresh `./scripts/verify.sh` counts)
- `docs/build-memory/COVERAGE_MATRIX.csv` (flip affected `Q#` rows to `implemented` / `verified`)
- `docs/build-memory/ARCHITECTURE_DECISIONS.md` (add a new ADR if a non-obvious architectural trade-off was made)
- `docs/build-memory/DEFERRALS.md` (record any Windows-hardware-only check that could not execute on Linux)
