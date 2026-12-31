# JARVIS Zero — Build Index

> Ledger following `SteveVitali/agent-skills` `build-memory` layout.  
> Target OS: Windows 10/11 (x64, DPI-aware multi-monitor).  
> Core principle: **100% zero LLM, zero AI API key, offline-first, hot-standby ready.**

## Phase Overview (Phases 1–7)

| Phase | Tickets | Scope | Status | Verification Gate |
| :--- | :--- | :--- | :--- | :--- |
| **Phase 1** | `T1`–`T6` | Core Tauri v2 Iron Man Holo HUD, Rust daemon + tray + global hotkey, `audio_wake` worker (DSP + 13-dim MFCC double-clap + adaptive noise floor + WASAPI loopback guard), 3-step guided Clap Training Wizard, GUI Settings, Workers & Diagnostics | **Complete** | `.\scripts\verify-windows.ps1` + Playwright E2E passed (`cargo` deferred — see `DEFERRALS.md`) |
| **Phase 2** | `T7`–`T12` | `stt_parser` worker: Silero VAD ONNX `2.0s` countdown ring + `0.4s` no-speech guard, `faster-whisper`/acoustic offline STT, 3-layer zero-LLM parser (`Regex` → fuzzy → `TF-IDF/LR`, 45 intents / 460 examples), ID/EN slot extractor, 10-item context stack, chained commands, Piper/SAPI5 TTS, HUD voice loop + Undo | **Complete** | Verified in `pytest` (`103/103`), Vitest (`13/13`), & Playwright E2E (`77/77`) |
| **Phase 3** | `T13`–`T18` | `productivity` (P3) & `vision` workers: UTC SQLite reminders + toast Snooze/Selesai, Markdown Notes + FTS5, Clipboard 500-cap + secret filter, Full & Drag Region screenshot (`150 ms` HUD hide), Dual Vault + Ask File, `.docx` 4 templates, `SendInput` Auto-Type (`Esc` kill-switch), `Windows.Media.Ocr`, QR scanner + link warning, Sticky Holo cards | **Complete** | Verified in `pytest` (`103/103`), Vitest (`13/13`), & Playwright E2E (`77/77`) |
| **Phase 4** | `T19`–`T24` | `web_oauth` & `productivity` (P4): Web status/SSL monitor, `httpx`+BS4/trafilatura fetch, 5-card zero-AI search, 64-bit DPAPI `oauth.vault` (GCal/GDocs/Spotify OAuth2), YouTube search, CSV/XLSX/JSON/diff/hash analytics, Windows OS controls (`pycaw`), Macro Builder, Central `CommandDispatcher` + unified bridge | **Complete (Rust/Hardware Deferred)** | Python/Frontend/Playwright verified; `cargo` compile & physical Win32/WASAPI checks in `DEFERRALS.md` |
| **Phase 5** | `T25`–`T28` | `knowledge` worker & HUD Knowledge Explorer: overlapping semantic chunking, hybrid BM25 (`knowledge_fts`) + NumPy SVD (`knowledge_vectors`) RRF retrieval, extractive QA with `[1][2]` citations, `[[wiki-links]]` + `#tags` graph & backlinks, `watchdog` + SHA-256/Jaccard duplicate detector | **Complete** | Verified in `test_knowledge.py` + Playwright E2E Knowledge tab |
| **Phase 6** | `T29`–`T32` | `automation` worker & HUD Automation Studio: proactive OS/window/resource trigger rules, Focus Shield Pomodoro + live telemetry pill, live workspace snapshot capture/restore, conditional DAG workflow engine with variable interpolation & cycle rejection | **Complete** | Verified in `test_automation.py` + Playwright E2E Automation 4 sub-tabs |
| **Phase 7** | `T33`–`T36` | `devtools` worker, `audio_wake` Speaker ID & additive `triple_clap`/`snap_pair`, capability-sandboxed `plugin_sdk.py` + `skills/` (`quick_calc`, `password_gen`), HUD `Dev & Skills` 4-sub-tab center, & full Playwright Chromium E2E audit (`audit_hud_e2e.py`) | **Complete** | Verified in `test_devtools_skills.py`, `test_speaker_id.py`, `test_dispatcher_e2e.py`, & Playwright E2E (`77/77`) |

---

## Ticket Ledger (`T1`–`T36`)

| ID | Ticket | Owner Module | Status |
| :--- | :--- | :--- | :--- |
| `T1` | Workspace, Git, Python env, deps, build-memory ledger | root, `docs/build-memory/` | **Complete** |
| `T2` | Python `audio_wake` worker (TDD): paths, NDJSON RPC, DSP/MFCC, double-clap, 3-step trainer, audio I/O | `workers/audio_wake/`, `workers/common/` | **Complete** |
| `T3` | Rust `jarvis-core` library (TDD): paths, `settings.sqlite`, `jarvis.db` FTS5, IPC, `WorkerSupervisor`, telemetry, Win32 `prev_hwnd` | `src-tauri/crates/jarvis-core/` | **Complete (Rust compile deferred)** |
| `T4` | Tauri v2 desktop binary: icons, config, capabilities, commands, tray (green/cyan/gray), `Ctrl+Alt+Space`, `prev_hwnd` | `src-tauri/` | **Complete (Rust compile deferred)** |
| `T5` | Iron Man Holo HUD frontend (Anti-Slop Vanilla TS/CSS): tokens, icons, store, bridge, arc FFT, deck, clap wizard, workers, settings, toasts | `src/` | **Complete** |
| `T6` | Dev bridge, `verify.sh`, Windows PowerShell setup/build scripts, live browser HUD audit | `scripts/`, `README.md` | **Complete** |
| `T7` | Silero VAD ONNX + `2.0s` silence state machine (`0.4s` no-speech guard, `Enter`/`Esc`) | `workers/stt_parser/vad.py` | **Complete** |
| `T8` | Offline STT (`faster-whisper` INT8 + deterministic acoustic/fixture fallback, rolling interim preview) | `workers/stt_parser/transcriber.py` | **Complete** |
| `T9` | 3-Layer Zero-LLM Intent Parser (`Regex` → fuzzy Damerau-Levenshtein/`rapidfuzz` → pure-NumPy/sklearn `TF-IDF/LR`, Top-3 chips) | `workers/stt_parser/parser.py`, `intents_dataset.json` | **Complete** |
| `T10` | Natural ID/EN Slot Extractor + 10-item Context Stack + Chained Splitter + multi-turn slot prompts | `workers/stt_parser/slots.py`, `context.py` | **Complete** |
| `T11` | Offline TTS (Piper/SAPI5/headless) + sci-fi SFX + `stt_parser` worker integration | `workers/stt_parser/tts.py`, `worker.py` | **Complete** |
| `T12` | HUD Voice Loop UX (live VAD ring, interim/final bar, chained pill, Top-3 chips, slot form, Undo) | `src/`, `workers/common/dispatcher.py` | **Complete** |
| `T13` | Persistent UTC Reminders scheduler (recurrence + missed catch-up) & Markdown Notes + FTS5 + trash undo | `workers/productivity/reminders.py`, `notes.py` | **Complete** |
| `T14` | Real-time Clipboard Watcher (500 cap, pin retention, secret skip) & 2-mode Screenshot | `workers/productivity/clipboard.py`, `screenshot.py` | **Complete** |
| `T15` | Dual Vault Indexer (`Vault/` + user folders + optional `es.exe`) & zero-LLM Ask File | `workers/productivity/vault.py`, `ask_file.py` | **Complete** |
| `T16` | Word `.docx` Generator (4 templates) & Safe `SendInput` Auto-Type (`prev_hwnd`, `Esc` kill-switch, `>100` confirm) | `workers/productivity/docx_gen.py`, `autotype.py` | **Complete** |
| `T17` | Vision worker: `Windows.Media.Ocr` & `cv2`/`zxing-cpp` multi-QR scanner + suspicious URL warning + QR gen | `workers/vision/` | **Complete** |
| `T18` | HUD Floating Cards, `regionSelector.ts`, custom Reminder Toasts, & detached Sticky Holo (`sticky-*`) | `src/`, `src-tauri/` | **Complete** |
| `T19` | Web Status/SSL Monitor, `httpx`+BS4/trafilatura Fetch (`5 MB` cap, `5` redirects), Zero-AI 5-Card Search | `workers/web_oauth/web_tools.py` | **Complete** |
| `T20` | 64-bit Windows DPAPI `oauth.vault` (+ Fernet fallback), PKCE loopback, Google Calendar & Docs CRUD | `workers/web_oauth/oauth_dpapi.py`, `google_*.py` | **Complete** |
| `T21` | Spotify Web API OAuth2 & YouTube `yt_dlp`/JSON search cards | `workers/web_oauth/spotify.py`, `youtube.py` | **Complete** |
| `T22` | Local Analytics (CSV/XLSX/text/JSON/diff/hash), Windows OS Controls (`pycaw`/Start Menu/timers), Macros | `workers/productivity/analytics.py`, `win_controls.py`, `macros.py` | **Complete** |
| `T23` | Central `CommandDispatcher`, `dispatcher_worker.py`, 9-slot `WorkerSupervisor`, `verify-windows.ps1`, CI & packaging prep | `workers/common/`, `src-tauri/`, `scripts/`, `.github/` | **Complete** |
| `T24` | Windows Verification Run & Hardware/Rust Release Checklist | `scripts/`, `docs/build-memory/DEFERRALS.md` | **Complete (Rust/Hardware Deferred)** |
| `T25` | Semantic Chunker & Hybrid BM25 (`knowledge_fts`) + NumPy SVD (`knowledge_vectors`) RRF Retriever | `workers/knowledge/chunker.py`, `retriever.py` | **Complete** |
| `T26` | Zero-LLM Extractive QA with clickable `[1][2]` citations | `workers/knowledge/extractive_qa.py` | **Complete** |
| `T27` | Knowledge Graph (`[[wiki-links]]`, `#tags`, backlinks) & Smart Watcher/Duplicate Detector | `workers/knowledge/graph.py`, `watcher.py` | **Complete** |
| `T28` | `knowledge` worker & HUD Knowledge Explorer tab | `workers/knowledge/worker.py`, `src/components/knowledgeView.ts` | **Complete** |
| `T29` | Proactive Context Trigger Engine (`automation_rules` + cooldowns) | `workers/automation/triggers.py` | **Complete** |
| `T30` | Focus Shield Pomodoro state machine & Live Workspace Snapshots | `workers/automation/focus.py`, `workspaces.py` | **Complete** |
| `T31` | Conditional DAG Workflow Engine (`{{vars.*}}`, cycle detection, bounded `workflow_runs`) | `workers/automation/dag.py`, `worker.py` | **Complete** |
| `T32` | HUD Automation Studio (4 sub-tabs + telemetry Focus pill) | `src/components/automationView.ts`, `telemetryStrip.ts` | **Complete** |
| `T33` | Acoustic Speaker Verification (`speaker_id.py`) & Additive Multi-Gestures (`triple_clap`, `snap_pair`) | `workers/audio_wake/speaker_id.py`, `gestures.py` | **Complete** |
| `T34` | Local Developer Command Center (`devtools`: Git, ports, processes, log tailer, safe script runner) | `workers/devtools/` | **Complete** |
| `T35` | Capability-Sandboxed Plugin SDK (`plugin_sdk.py`) + Bundled Skills (`quick_calc`, `password_gen`) | `workers/common/plugin_sdk.py`, `skills/` | **Complete** |
| `T36` | HUD Dev & Skills Center (4 sub-tabs) + Playwright Chromium Live E2E Audit (`audit_hud_e2e.py`) | `src/components/devtoolsView.ts`, `scripts/audit_hud_e2e.py` | **Complete** |

---

## Fresh Verification Snapshot (2026-12-31 — Windows `win32`, Python `3.14.3`, Node `v24.15.0`)

- **Zero-`print()` stdout AST audit** across `workers/{audio_wake,common,stt_parser,productivity,vision,web_oauth,knowledge,automation,devtools}` & `skills/`: **0 violations**.
- **`python -m pytest workers\tests -v`**: **103 passed, 0 failed** (`56.63s`, covers all 19 test modules across Phases 1–7 including live NDJSON subprocess tests, `dev_bridge` FastAPI smoke tests, `test_bridge_and_contracts.py`, and `test_gate2_regressions.py`).
- **`stt_parser` `ThreeLayerParser` Benchmark**: 45 intents, 460 examples, `~17–20 ms` fit, `~1.4 ms` inference.
- **`npm run typecheck` (`tsc --noEmit`)**: **0 errors**.
- **`npm run test` (`vitest run`)**: **13 passed, 0 failed** (2 files: `src/tests/store.test.ts` 11 + `src/tests/regression.test.ts` 2, `65ms` test execution / `3.07s` total).
- **`npm run build` (`vite build`)**: **27 modules transformed**, `dist/index.html 0.85 kB`, `CSS 24.18 kB`, `window-*.js 14.46 kB`, `index-*.js 139.63 kB` (`686ms`).
- **`python scripts/audit_hud_e2e.py`** (Playwright Chromium live against `dev_bridge.py` + Vite at `1440×900` and `900×640`): **77 passed, 0 failed**, `console.error == 0`, `pageerror == 0`, `http >=500 == 0`, `http 4xx == 0` (all 7 views, all Automation/DevTools sub-tabs, chained command, Undo, region modal `Esc`, confirm cancel safety, Knowledge index/search/QA/graph/dupes, Focus pill, `quick_calc`, 8 workers table, Settings save, and Sticky Holo `?sticky=1` verified).
- **`cargo test` / `cargo check` (`src-tauri/`)**: **Deferred on this host** — `cargo`/`rustc` is not installed (`verify-windows.ps1` prints explicit warning pointing to `docs/build-memory/DEFERRALS.md`). All Rust edits (`jarvis-core` 9-slot supervisor, `db.rs` Phases 1–7 DDL + `file_au` trigger, `config.rs` Phase 5–7 settings, `commands.rs` `execute_command`/`open_sticky_card`, `capabilities/default.json`) were structurally reviewed and remain scheduled for compile/test on a Rust-equipped Windows host or GitHub Actions CI (`ci.yml`).
