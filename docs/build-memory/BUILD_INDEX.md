# JARVIS Zero — Build Index

> Ledger following `SteveVitali/agent-skills` `build-memory` layout.  
> Target OS: Windows 10/11 (x64, DPI-aware multi-monitor).  
> Core principle: **100% zero LLM, zero AI API key, offline-first, hot-standby ready.**

## Phase Overview (Phases 1–7)

| Phase | Tickets | Scope | Status | Verification Gate |
| :--- | :--- | :--- | :--- | :--- |
| **Phase 1** | `T1`–`T6` | Core Tauri v2 Iron Man Holo HUD, Rust daemon + tray + global hotkey, `audio_wake` worker (DSP + 13-dim MFCC double-clap + adaptive noise floor + WASAPI loopback guard), 3-step guided Clap Training Wizard, GUI Settings, Workers & Diagnostics | **Complete** | Verified local + GitHub Actions Linux & Windows (`cargo test`, `cargo check`, NSIS build) |
| **Phase 2** | `T7`–`T12` | `stt_parser` worker: Silero VAD ONNX `2.0s` countdown ring + `0.4s` no-speech guard, `faster-whisper`/acoustic offline STT, 3-layer zero-LLM parser (`Regex` → fuzzy → `TF-IDF/LR`, 45 intents / 460 examples), ID/EN slot extractor, 10-item context stack, chained commands, Piper/SAPI5 TTS, HUD voice loop + Undo | **Complete** | Verified in `pytest` (`103/103`), Vitest (`13/13`), & Playwright E2E (`77/77`) |
| **Phase 3** | `T13`–`T18` | `productivity` (P3) & `vision` workers: UTC SQLite reminders + toast Snooze/Selesai, Markdown Notes + FTS5, Clipboard 500-cap + secret filter, Full & Drag Region screenshot (`150 ms` HUD hide), Dual Vault + Ask File, `.docx` 4 templates, `SendInput` Auto-Type (`Esc` kill-switch), `Windows.Media.Ocr`, QR scanner + link warning, Sticky Holo cards | **Complete** | Verified in `pytest` (`103/103`), Vitest (`13/13`), & Playwright E2E (`77/77`) |
| **Phase 4** | `T19`–`T24` | `web_oauth` & `productivity` (P4): Web status/SSL monitor, `httpx`+BS4/trafilatura fetch, 5-card zero-AI search, 64-bit DPAPI `oauth.vault` (GCal/GDocs/Spotify OAuth2), YouTube search, CSV/XLSX/JSON/diff/hash analytics, Windows OS controls (`pycaw`), Macro Builder, Central `CommandDispatcher` + unified bridge | **Complete (Hardware Deferred)** | Python/Frontend/Playwright/Rust/NSIS verified via GitHub Actions; physical Win32/WASAPI checks in `DEFERRALS.md` |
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

## JARVIS Zero v2.0 Upgrade (Milestones M1–M5)

| Milestone | Scope | Status | Key Modules |
| :--- | :--- | :--- | :--- |
| **M1** | Real offline `faster-whisper` STT (`tiny`/`base`/`small`/`medium`, no fake `"cek status"` fallback, honest `model_not_ready`/`stt.error`), local colloquial ID/EN/Jaksel normalizer + phonetic repair, `CorrectionMemory` (`nlu_corrections`), optional ONNX multilingual embeddings, unified Tool Registry (`CORE_TOOLS` + `skills/*/manifest.json`), 57 intents / 575 examples, 12 new Tier 1 OS/utility actions & fuzzy app launch | **Complete** | `workers/stt_parser/{model_manager,normalizer,semantic_nlu,tool_registry,transcriber,parser,worker}.py`, `workers/productivity/win_controls.py`, `workers/common/{db_schema,dispatcher}.py`, `src-tauri/` |
| **M2** | Multi-cluster double-clap detector (`templates` / `negative_templates`, Dynamic Gain Normalization, `120–850ms` flexible window, keyboard burst guard), 6-pair multi-distance Trainer (`near`/`medium`/`far`, friendly Indonesian guidance), `"Bukan tepukan"` false-trigger blacklist, mic hot-switch, optional local wake word (`disabled` by default) | **Complete** | `workers/audio_wake/{dsp,clap_detector,trainer,audio_io,wakeword,worker}.py` |
| **M3** | Full-screen 70% dark translucent overlay (`rgba(7,11,18,0.70)`), centered organic breathing/audio-reactive Voice Circle (`rAF` auto-stop), adaptive large spatial result cards (Folder/Image/Doc/Media/Info, Quick Look, Copy/Pin), silent-first typewriter responses (`tts_muted: true` default), `stageView.ts` fix so responses remain visible alongside cards | **Complete** | `src/styles/{tokens,hud}.css`, `src/components/{voiceCircle,resultCards,stageView,icons}.ts`, `src-tauri/src/commands.rs` |
| **M4** | 4-menu Glass Drawer (`Routines & Automation`, `Perpustakaan & File`, `Latih Tepukan`, `Pengaturan`), simple 1-level Routines Automation (presets, natural-sentence creator, vertical block builder, zero DAG/JSON textareas), jargon-free 6-orb Clap Trainer (dev sim buttons gated behind `developer_mode`), clean Settings + collapsible Advanced (8 workers, OAuth), honest First-Run Onboarding | **Complete** | `workers/automation/{routines,worker}.py`, `src/components/{glassDrawer,automationView,clapWizardView,settingsView,onboardingView}.ts`, `src/main.ts` |
| **M5** | v2 NLU/STT, multi-cluster clap, and routine pytest suites, updated Vitest v2 assertions, rewritten Playwright E2E + 7-Axis DOM audit (onboarding, full-screen overlay, natural `time_now`/`calc_eval`, 4-menu drawer, simple automation, clean trainer, library `knowledge.index_vault`, settings & 8 workers, Sticky Holo), CI `faster-whisper` deps, docs sync & `ADR-012` | **Complete** | `workers/tests/test_v2_*.py`, `src/tests/store.test.ts`, `scripts/audit_hud_e2e.py`, `.github/workflows/ci.yml`, `docs/` |

---

## JARVIS Zero v3.0 Stability, STT & Cyber-Vignette Luxury (Milestones V3-M1–V3-M5)

| Milestone | Scope | Status | Key Modules |
| :--- | :--- | :--- | :--- |
| **V3-M1** | Non-blocking async `#[tauri::command]` via `spawn_blocking`, `Arc<Mutex<...>>` `AppState`, singleton localhost HTTP RPC bridge (`start_local_rpc_bridge`) + `SupervisorHttpClient` (eliminates duplicate 8-worker split-brain!), lazy on-demand spawning of `vision`/`web_oauth`/`knowledge`/`devtools`, `tasks` table in Rust & Python | **Complete** | `src-tauri/crates/jarvis-core/src/{supervisor,db,lib}.rs`, `src-tauri/src/{commands,main}.rs`, `workers/common/{db_schema,dispatcher_worker}.py` |
| **V3-M2** | Deadlock-free queue+consumer `SharedMicCapture` with native sample-rate fallback (fixes PortAudio deadlock!), non-blocking `defer_load=True` + CPU INT8 default + `warm_load_async()` + `initial_prompt` + `loaded_model_size`, `settings.sqlite` startup read, throttled `stt.level` & `models.ready`, lock release during Whisper finalization | **Complete** | `workers/stt_parser/{transcriber,worker}.py` |
| **V3-M3** | Persistent `TaskManager` CRUD (`task.*`), 1s live timer ticker (`win.timer_tick`/`win.timer_done`), `win.timer_cancel_all`, `WEB_SERVICE_URLS` + Registry App Paths + auto-index + smart web fallback (`buka google`, `buka spotify di chrome`), upgraded Voidtools Everything-CLI (`find_everything_cli`, `-sort date-modified-descending`, depth-2 scan fallback), clean `context.py` anaphora guard, new dispatcher/bridge routes | **Complete** | `workers/productivity/{tasks,win_controls,vault,worker,p3_handlers,p4_handlers}.py`, `workers/stt_parser/context.py`, `workers/common/dispatcher.py`, `scripts/dev_bridge.py`, `src/bridge/jarvisBridge.ts` |
| **V3-M4** | Super-NLU **69 intents / 2,623 unique ID/EN/Jaksel utterances**, `rapidfuzz` installed + added to `requirements-windows.txt` & `ci.yml`, `scripts/build_nlu_dataset.py`, expanded Whisper phonetic normalizer, rich slots (`web_open` site/browser, `task_*`, `timer_seconds`, `unit_convert`), hybrid word (1–2) + char_wb (3–4) TF-IDF (~233–250ms fit) | **Complete** | `scripts/build_nlu_dataset.py`, `workers/stt_parser/{intents_dataset.json,normalizer,slots,parser}.py`, `workers/requirements-windows.txt`, `.github/workflows/ci.yml` |
| **V3-M5** | GPU-fast **Cyber-Vignette Luxury** HUD (removed heavy full-screen blur, added `.hud-reticle` & `.live-hud-strip`), Precision Cyber-Arc Voice Core (`DPR <= 1.5`), live HUD strip (Timer/Pomodoro/Tasks/Whisper status), Tasks & Active Timers panels inside 1-level Automation, zero-flicker 1s DOM clock patching, `test_v3_stability_and_features.py`, upgraded Playwright E2E | **Complete** | `src/styles/{tokens,hud}.css`, `src/components/{voiceCircle,stageView,automationView,icons}.ts`, `src/main.ts`, `workers/tests/test_v3_stability_and_features.py`, `scripts/audit_hud_e2e.py` |

---

## Fresh Verification Snapshot (2026-12-31 — v4.0 Local Windows `win32`, Python `3.14.3`, Node `v24.15.0`)

- **Zero-`print()` stdout AST audit** across `workers/{audio_wake,common,stt_parser,productivity,vision,web_oauth,knowledge,automation,devtools}` & `skills/`: **0 violations**.
- **`python -m pytest workers\tests -v`** (via `verify-windows.ps1`): **124 passed, 0 failed** (`83.11s`, includes new `test_v4_oom_vad_and_super_nlu.py` covering async ONNX boot, mini-batch/cache, Whisper OOM fallback, real-mic soft VAD + pre-roll + timeouts, 6 new intents, NSIS skills config & PDH-safe `psutil`).
- **`stt_parser` Live Host Smoke Test (`C:\Users\p\AppData\Local\JarvisZero`)**: `ping` in **`1.800s`** (down from `26.91s` — **15× faster!**), `parser.parse("jam berapa sekarang")` total **`1.826s`**, **zero `BFCArena` OOM crashes**, **75 registered intents (63 dataset intents + 12 skill intents), 2,887 total examples** (`2,772` dataset unique examples, `fit=299.6ms`), honest `stt_loaded: false` + `memory_budget: { avail_commit_gb: 1.68, recommended_model: "base" }`.
- **`npm run typecheck` (`tsc --noEmit`)**: **0 errors**.
- **`npm run test` (`vitest run`)**: **14 passed, 0 failed** (2 files: `src/tests/store.test.ts` 12 + `src/tests/regression.test.ts` 2, `55ms` tests / `2.57s` total).
- **`npm run build` (`vite build`)**: **21 modules transformed**, `dist/index.html 0.85 kB`, `CSS 22.84 kB`, `JS 112.96 kB` (`857ms`).
- **`python scripts/audit_hud_e2e.py`** (Playwright Chromium live against `dev_bridge.py` + Vite at `1440×900` and `900×640`): **61 passed, 0 failed**, `console.error == 0`, `pageerror == 0`, `http >=500 == 0`, `http 4xx == 0` (`31s`).
- **Rust `cargo test` / `cargo check` (`src-tauri/`) & Windows NSIS Installer**: Pending GitHub Actions push for v4.0. Local workstation lacks `cargo`/`rustc` on `PATH`; see `docs/build-memory/DEFERRALS.md`.

---

## JARVIS Zero v4.0 Root-Cause Stability, Low-RAM Whisper & Real-Mic VAD (Milestones V4-M1–V4-M5)

| Milestone | Scope | Status | Key Modules |
| :--- | :--- | :--- | :--- |
| **V4-M1** | Eliminated `RPC timeout waiting for dispatcher.execute` & ONNX OOM (`GlobalMemoryStatusEx` `< 1.6 GB` skip, `enable_cpu_mem_arena=False`, mini-batch `8` over `<= 4` samples/intent, SHA-256 `.npz` centroid cache, non-blocking `async_onnx=True` thread in `ThreeLayerParser`); C++ `rapidfuzz.process.extract` + conditional `token_set_ratio`; fixed flattened NSIS `skills/` bundle (`quick_calc/*` & `password_gen/*`); bumped `execute_command` timeout to `25s` | **Complete** | `workers/stt_parser/{semantic_nlu,parser}.py`, `src-tauri/tauri.conf.json`, `src-tauri/src/commands.rs` |
| **V4-M2** | Host RAM/commit budget detection (`get_memory_budget()`), `OfflineTranscriber` OOM auto-fallback (prefers smaller installed model or flags `oom_fallback_needed` with honest Indonesian error + automatic background download of `Whisper base` 145 MB), `stt.switch_model` RPC, RAM-aware `include_embedding` default, real-mic soft Realtek VAD (`_noise_rms=0.0012`, `0.0022` RMS floor, `0.48s` pre-roll buffer, `force_flush` soft-audio promotion, `max_utterance_s=15s`, `max_idle_s=12s`), mic level scale `35×` | **Complete** | `workers/stt_parser/{model_manager,transcriber,vad,worker}.py` |
| **V4-M3** | Added 6 everyday intents (`weather_check` via zero-key `wttr.in` with offline fallback, `stopwatch_start`/`stop`/`status`, `password_gen` wired to bundled `skills/password_gen`, `folder_open` for Downloads/Documents/Desktop/Pictures/Vault), rebuilt dataset `v4.0.0` (63 dataset intents / 2,772 unique examples; 75 total with skills), guarded all `psutil` calls against Windows PDH failures | **Complete** | `scripts/build_nlu_dataset.py`, `workers/stt_parser/{intents_dataset.json,parser,slots}.py`, `workers/web_oauth/{web_tools,worker}.py`, `workers/productivity/{win_controls,p4_handlers}.py`, `workers/common/dispatcher.py` |
| **V4-M4** | Honest 4-state Voice Model HUD chip (`Mengunduh`, `Memuat`, green `Siap` only when `stt_loaded === true`, clickable amber `RAM kurang · Klik pakai Base (145 MB)` recovery chip), RAM-aware Onboarding view showing `avail_commit_gb` & recommended model, safe Voice Circle click guard | **Complete** | `src/components/{stageView,onboardingView}.ts`, `src/main.ts` |
| **V4-M5** | Added `test_v4_oom_vad_and_super_nlu.py` (6 tests), live real-host smoke test confirming `1.80s` boot & zero `BFCArena` spam, fresh `verify-windows.ps1` (`124/124` pytest, `14/14` Vitest) + `audit_hud_e2e.py` (`61/61`), docs & `ADR-014` | **Complete** | `workers/tests/test_v4_oom_vad_and_super_nlu.py`, `docs/build-memory/*` |
