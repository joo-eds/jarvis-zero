# JARVIS Zero — Build Index

> Ledger following `SteveVitali/agent-skills` `build-memory` layout.  
> Target OS: Windows 10/11 (x64, DPI-aware multi-monitor).  
> Core principle: 100% zero LLM, zero AI API key, offline-first, hot-standby ready.

## Phase Overview

| Phase | Scope | Status | Verification Gate |
| :--- | :--- | :--- | :--- |
| **Phase 1** | Core Tauri v2 Iron Man Holo HUD, Rust daemon + tray + global hotkey, Python `audio_wake` worker (DSP + 13-dim MFCC double-clap + adaptive noise floor + WASAPI loopback suppression), 3-step guided Clap Training Wizard, Settings GUI, Workers & Diagnostics | Complete | `./scripts/verify.sh` passed (6/6, 0 warnings) + live browser HUD audit passed |
| **Phase 2** | `faster-whisper` (`base`/`small` INT8) hot-standby, Silero VAD 2.0s countdown ring, rolling interim decode, Piper/SAPI TTS, 3-layer parser (`Regex` → `rapidfuzz` → `TF-IDF/LR`), slot extractor ID/EN, 10-item context stack, chained commands, undo log | Planned | Deferred until Phase 1 complete |
| **Phase 3** | Reminders daemon + custom toast, Markdown Notes + FTS5, Clipboard watcher (500 cap, sensitive skip), Screenshot (Full & Drag), Vault + dual index, drag-out & sticky pinned cards, `Windows.Media.Ocr`, `zxing-cpp` QR, `python-docx` 4 templates, `SendInput` auto-type (`Esc` kill-switch) | Planned | Deferred until Phase 2 complete |
| **Phase 4** | Web status monitor, `httpx`/`trafilatura` fetch, 5-card zero-AI search, Google Calendar OAuth2, Google Docs OAuth2, Spotify Web API OAuth2, YouTube `yt-dlp`, lightweight analytics toolkit, Windows OS controls, GPU/temp/battery telemetry, GUI macro builder, drop-in `skills/`, portable `.exe` packaging | Planned | Deferred until Phase 3 complete |

## Phase 1 Tickets

| ID | Ticket | Owner Module | Status |
| :--- | :--- | :--- | :--- |
| T1 | Workspace, Git, `.venv`, apt deps, build-memory ledger | root, `docs/build-memory/` | Complete |
| T2 | Python `audio_wake` worker (TDD): paths, NDJSON RPC, DSP/MFCC, double-clap detector, 3-step trainer, audio I/O | `workers/` | Complete |
| T3 | Rust `jarvis-core` library (TDD): paths, `settings.sqlite`, `jarvis.db` FTS5, IPC, `WorkerSupervisor`, telemetry, Win32 window ops | `src-tauri/crates/jarvis-core/` | Complete |
| T4 | Tauri v2 desktop binary: icons, config, capabilities, commands, tray (green/cyan/gray), hotkey (`Ctrl+Alt+Space`), `prev_hwnd` capture | `src-tauri/` | Complete |
| T5 | Iron Man Holo HUD frontend (Anti-Slop Vanilla TS/CSS): tokens, icons, store (TDD), bridge, arc FFT visualizer, command deck, clap wizard, workers/logs, settings, toasts/confirm | `src/` | Complete |
| T6 | Dev bridge, `scripts/verify.sh`, Windows setup/build scripts, README, live HUD inspection, 2-pass self-review | `scripts/`, `README.md` | Complete |

## Verification Snapshot (2026-12-31)

- `rg print()` in `workers/audio_wake` & `workers/common`: **0 calls** (stdout stays pure NDJSON).
- `.venv/bin/pytest workers/tests -v`: **18 passed, 0 failed** (0.60s).
- `npm run typecheck`: **0 errors**.
- `npm run test`: **3 passed, 0 failed** (9ms).
- `npm run build`: **dist/index.html 0.84 kB, CSS 17.50 kB, JS 57.76 kB** (532ms).
- `cargo test --manifest-path src-tauri/Cargo.toml -p jarvis-core`: **7 passed, 0 failed** (0.83s, includes live Rust->Python spawn, `clap.detected`, and `SIGKILL` crash recovery).
- `cargo check --manifest-path src-tauri/Cargo.toml`: **0 warnings, 0 errors** (1.89s).
- Live browser HUD audit (`1440x900`, `dev_bridge.py` + Vite): **0 console errors**, all 4 views verified (`Command Deck`, `Clap Trainer`, `Workers & Log`, `Settings`), full 3-step calibration + `8/8 sampel` + `87%` threshold + desk thud rejection + post-trainer `#btn-sim-clap` wake verified with zero overlap/clipping.
- Note: Minor CSS refinement after screenshot review (`.command-shell > svg` scope fix for dark contrast on Send button icon) verified via `./scripts/verify.sh` build; Windows 10/11 hardware checks tracked in `DEFERRALS.md`.
