# AGENTS.md — Canonical Guide for AI & Agentic Contributors

> **Read this file FIRST** before modifying any file in this repository.  
> Every human and autonomous agent (Antigravity, Claude Code, Codex, Cursor, Goose, Devin) MUST obey the invariants, boundaries, and verification gates documented here.

---

## 1. Project Identity & Hard Invariants

**JARVIS Zero** is a **Windows 10/11 desktop assistant** built with **Tauri v2 (Rust + WebView2)** + **8 isolated Python skill workers + central dispatcher + sandboxed `skills/`** and an **Iron Man Holo** HUD.

### Non-Negotiable Constraints (Never Violate)
1. **ZERO LLM & ZERO AI API KEY:** Never introduce OpenAI, Anthropic, Gemini, Groq, Ollama, HuggingFace generative models, or any generative LLM dependency. Intelligence comes strictly from deterministic pipelines: DSP/MFCC, Silero VAD ONNX (with RMS/ZCR fallback), Faster-Whisper INT8 / offline acoustic STT, 3-layer parser (`Regex` → fuzzy Damerau-Levenshtein/`rapidfuzz` → pure-NumPy/sklearn `TF-IDF + Logistic Regression`), local SQLite FTS5, BM25 + SVD/LSA hybrid RAG, extractive sentence-scoring QA, DAG automation, and classic statistical/text analysis.
2. **Offline-First Core:** All core capabilities (double-clap/triple-clap wake, speaker ID, STT, notes, reminders, clipboard, screenshot, Vault, OCR, QR, `.docx`, auto-type, local analytics, Knowledge RAG/Graph, Focus/DAG Automation, DevTools, and Skills SDK) MUST work 100% offline. Network is only used when an explicit web/Google/Spotify command is invoked (`web_oauth`), and tests run deterministically offline.
3. **Pure NDJSON Stdout on Workers:** Python workers communicate over `stdin`/`stdout` using line-delimited JSON-RPC 2.0. **NEVER use `print()` to `stdout`** anywhere inside `workers/` runtime packages or `skills/`; log strictly to `stderr` via `workers.common.rpc.log_stderr`.
4. **Capture `prev_hwnd` Before HUD Focus Steal:** Because the HUD takes keyboard focus on summon (Q46), `src-tauri/src/commands.rs::summon_hud()` MUST capture `capture_foreground_hwnd()` **before** showing/focusing the window so Auto-Type (`SendInput`) can restore focus cleanly.
5. **Anti-Slop UI Rules:** Vanilla TypeScript + Vanilla CSS only (no Tailwind, no React/Vue bloat). No purple/indigo radial gradients, no raw emojis as UI icons (use `src/components/icons.ts` `1.65px` inline SVGs), max 2 fonts (`Space Grotesk` + `JetBrains Mono` with `tabular-nums`), full 8-state buttons, `0ms` high-frequency transitions, `140ms cubic-bezier(0.23, 1, 0.32, 1)` standard transitions, `:active scale(0.97)`, and `requestAnimationFrame` auto-stop when hidden.
6. **Honest Telemetry & Honest Status:** Never fabricate vanity stats, fake GPU metrics, or pretend unimplemented/stopped workers are running. Missing hardware sensors return `null` (`N/A` in UI); worker slots report their true `WorkerState` (`running`, `starting`, `crashed`, `stopped`, or `planned`).
7. **Evidence Before Completion Claims:** Never claim a ticket or phase is done without running the canonical verification pipeline (`./scripts/verify.sh` on Linux/CI or `.\scripts\verify-windows.ps1` + `python scripts/audit_hud_e2e.py` on Windows) fresh and inspecting the actual output. Explicitly record any host-missing toolchecks (such as `cargo` on a Rust-less host) in `docs/build-memory/DEFERRALS.md`.

---

## 2. Repository Map

```text
jarvis-zero/
├── AGENTS.md                         # Canonical rules, invariants, repo map & commands
├── CLAUDE.md                         # Agent entry pointer to AGENTS.md & build memory
├── PRD.md                            # Product requirements (Q1–Q70 + Phase 5–7 Q71–Q78)
├── ARCHITECTURE.md                   # System topology, 8-worker RPCs, DB DDL, dispatcher & HUD
├── WORKFLOW.md                       # TDD, failure-case testing, 2-pass self-review, 7-Axis gate
├── ROADMAP.md                        # 7-Phase systematic ticket plan (T1–T36)
├── README.md                         # Quickstart for Windows 10/11 & Linux CI dev
├── docs/
│   ├── BLUEPRINT.md                  # Master blueprint (Q1–Q70 + Phase 5–7 Q71–Q78 addendum)
│   └── build-memory/
│       ├── BUILD_INDEX.md            # Live ledger of Phases 1–7 (T1–T36) & verify snapshots
│       ├── ARCHITECTURE_DECISIONS.md # ADRs (ADR-001 through ADR-011)
│       ├── COVERAGE_MATRIX.csv       # Traceability matrix Q1–Q78 -> files & status
│       └── DEFERRALS.md              # Explicit host/Rust/hardware verification gaps
├── src-tauri/
│   ├── Cargo.toml                    # Cargo workspace (desktop binary + jarvis-core)
│   ├── tauri.conf.json               # Transparent always-on-top HUD window (hidden at boot)
│   ├── capabilities/default.json     # Window permissions for ["main", "sticky-*"]
│   ├── src/{main.rs,commands.rs}     # Tray (green/cyan/gray), hotkey, 9-slot IPC, Sticky Holo
│   └── crates/jarvis-core/           # Pure Rust core (paths, config, db, ipc, supervisor, telemetry, window_win)
├── workers/
│   ├── pyproject.toml                # Worker package metadata & pytest config
│   ├── requirements-windows.txt      # Windows 10/11 Python runtime requirements
│   ├── common/                       # paths.py, rpc.py, db_schema.py, dispatcher.py, dispatcher_worker.py, plugin_sdk.py
│   ├── audio_wake/                   # Phase 1 + 7: DSP, 13-dim MFCC, double/triple-clap, snap_pair, speaker_id, trainer
│   ├── stt_parser/                   # Phase 2: Silero VAD 2s, Faster-Whisper/acoustic STT, 3-layer parser, slots, context, TTS
│   ├── productivity/                 # Phase 3 + 4: reminders, notes, clipboard, screenshot, vault, ask_file, docx, autotype, analytics, win_controls, macros
│   ├── vision/                       # Phase 3: Windows.Media.Ocr + OpenCV/zxing-cpp QR scanner & generator
│   ├── web_oauth/                    # Phase 4: DPAPI oauth.vault, web status/fetch/search, GCal, GDocs, Spotify, YouTube
│   ├── knowledge/                    # Phase 5: chunker, BM25+SVD hybrid retriever, extractive QA, wiki-link graph, watcher/dedupe
│   ├── automation/                   # Phase 6: proactive triggers, Focus Pomodoro shield, workspace snapshots, DAG workflow engine
│   ├── devtools/                     # Phase 7: Git status/log/diff, ports, processes, log tailer, safe script runner
│   └── tests/                        # Pytest TDD, subprocess & Gate 2 regression suites (19 test modules)
├── skills/                           # Phase 7 drop-in capability-sandboxed plugins
│   ├── quick_calc/                   # Safe AST arithmetic & unit converter (no eval)
│   └── password_gen/                 # CSPRNG secrets password & passphrase generator
├── src/                              # Vanilla TS/CSS Iron Man Holo HUD (7 views + Sticky Holo)
│   ├── main.ts                       # App bootstrap, 7-tab shell, WS/Tauri event wiring & sticky window mode
│   ├── state/store.ts                # HUD state machine (standby/listening/processing/confirming/stay_idle)
│   ├── bridge/jarvisBridge.ts        # Dual-mode bridge (Tauri IPC or dev_bridge.py REST/WS)
│   ├── utils/html.ts                 # HTML escaping & byte formatting helpers
│   ├── tests/{store,regression}.test.ts # Vitest unit & Gate 2 regression suites (13 tests)
│   ├── components/                   # ArcVisualizer, Deck, Knowledge, Automation, DevTools, ClapWizard, Workers, Settings, RegionSelector, Toasts, Telemetry, Icons
│   └── styles/{tokens.css,hud.css}   # Aerospace obsidian-navy cyan tokens & chamfer geometry
├── scripts/
│   ├── verify.sh                     # Cross-platform 7-step verification script (Linux/macOS/Git Bash)
│   ├── verify-windows.ps1            # Windows PowerShell 7-step verification pipeline
│   ├── dev_bridge.py                 # FastAPI + WebSocket bridge supervising all 8 workers + dispatcher
│   ├── audit_hud_e2e.py              # Playwright Chromium E2E + 7-Axis Anti-Slop DOM audit (1440x900 & 900x640)
│   ├── setup-windows.ps1             # Windows 10/11 dependency setup
│   └── build-windows.ps1             # Windows 10/11 Tauri v2 release + NSIS build
└── .github/workflows/ci.yml          # Automated Linux & Windows CI verification jobs
```

---

## 3. Mandatory Reading Order for New Agent Sessions

When starting work on a ticket or maintenance task:
1. Read `docs/build-memory/BUILD_INDEX.md` to see the latest completed phase, ticket status, and verification snapshot.
2. Read `ROADMAP.md` for ticket scope (`T1`–`T36`), dependencies, and done criteria.
3. Read `ARCHITECTURE.md` and `docs/build-memory/ARCHITECTURE_DECISIONS.md` to honor IPC contracts, SQLite WAL schemas, and thread/focus invariants.
4. Read `WORKFLOW.md` for the TDD, Anti-Slop 7-Axis Gate, and 2-Pass Self-Review procedure.
5. Check `docs/build-memory/DEFERRALS.md` before assuming any OS/hardware feature or `cargo` toolchain is available on the current host.

---

## 4. Canonical Commands

| Purpose | Command |
| :--- | :--- |
| **Full verification (Windows PowerShell)** | `.\scripts\verify-windows.ps1` |
| **Full verification (Linux / CI / bash)** | `./scripts/verify.sh` |
| **Live Browser E2E + 7-Axis Anti-Slop Audit** | `python scripts/audit_hud_e2e.py` |
| Python worker tests only | `python -m pytest workers/tests -v` (or `.venv/bin/pytest workers/tests -v`) |
| Frontend typecheck + Vitest + production bundle | `npm run typecheck && npm run test && npm run build` |
| Rust core + supervisor integration tests | `cargo test --manifest-path src-tauri/Cargo.toml -p jarvis-core -- --nocapture` |
| Tauri desktop compile check | `cargo check --manifest-path src-tauri/Cargo.toml` |
| Live browser preview with all Python workers | `JARVIS_AUDIO_HEADLESS=1 python scripts/dev_bridge.py` + `npm run dev` |
| Windows 10/11 release build | `.\scripts\setup-windows.ps1` then `.\scripts\build-windows.ps1` |

---

## 5. Build-Memory Update Discipline

After finishing any ticket or milestone, you MUST update:
- `docs/build-memory/BUILD_INDEX.md` (ticket status + exact fresh verification counts)
- `docs/build-memory/COVERAGE_MATRIX.csv` (flip affected `Q#` rows to `implemented` / `verified` / `implemented_unverified_win`)
- `docs/build-memory/ARCHITECTURE_DECISIONS.md` (add a new ADR if a non-obvious architectural trade-off was made)
- `docs/build-memory/DEFERRALS.md` (record any Windows-hardware or missing-toolchain check that could not execute on the current host)
