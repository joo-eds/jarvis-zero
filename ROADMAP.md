## v2.0 Overhaul — Full Local STT, Semantic NLU, Multi-Cluster Clap & Minimalist Voice Circle (`M1`–`M5`) — **COMPLETE**

| Milestone | Scope | Key Modules | Status |
| :--- | :--- | :--- | :--- |
| **`M1`** | Real `faster-whisper` INT8 STT (hapus fallback `"cek status"`), `ModelManager`, normalizer ID/EN/Whisper, `UnifiedToolRegistry` (57 intent), `CorrectionMemory` self-learning, kontrol OS & fuzzy app discovery | `workers/stt_parser/{transcriber,model_manager,normalizer,tool_registry,semantic_nlu,parser,slots,worker}.py`, `workers/productivity/{win_controls,p4_handlers}.py`, `workers/common/dispatcher.py` | **Complete** |
| **`M2`** | Dynamic Gain Normalization, `ClapProfile` v2 multi-cluster (`near/medium/far`) + blacklist `"Bukan tepukan"` + keyboard guard, 6-pair trainer, mic hot-switch, wake word lokal opsional | `workers/audio_wake/{dsp,clap_detector,trainer,audio_io,wakeword,worker}.py` | **Complete** |
| **`M3`** | Full-screen 70% dark translucent overlay, `VoiceCircle` fluid organic orb, smooth typewriter response, adaptive 1/2/3/scroll large interactive floating cards + Quick Look / Folder Peek | `src/styles/{tokens,hud}.css`, `src/components/{voiceCircle,resultCards,stageView}.ts`, `src-tauri/src/{commands,main}.rs` | **Complete** |
| **`M4`** | 4-menu slide-over `GlassDrawer`, 1-level simple `RoutineManager` Automation (presets + vertical steps + natural sentence creator), clean 6-pair Trainer UI, First-Run Onboarding, `Advanced` settings section | `workers/automation/{routines,worker}.py`, `src/components/{glassDrawer,automationView,clapWizardView,onboardingView,settingsView}.ts`, `src/main.ts` | **Complete** |
| **`M5`** | v2 automated tests (37+ natural phrases, multi-distance clap, routines), Playwright Chromium E2E audit v2, GitHub Actions CI (`verify-linux`, `verify-windows`, `e2e-hud`) & Windows NSIS `.exe` build | `workers/tests/test_v2_*.py`, `src/tests/store.test.ts`, `scripts/audit_hud_e2e.py`, `.github/workflows/{ci,build-windows}.yml` | **Complete** |

---

# ROADMAP.md — Systematic 7-Phase Execution Plan (Core → Full Cognitive & Automation Suite)

> Total systematic plan: **7 Phases · 36 Atomic Tickets (`T1`–`T36`)**  
> All **8 Python skill workers + Central `dispatcher` + `skills/` SDK + 7-tab Iron Man Holo HUD** are implemented and verified across Python (`pytest`), TypeScript/Vitest/Vite, and Playwright Chromium E2E (`1440×900` & `900×640`). Rust/Tauri native compilation and physical Windows hardware checks are tracked in `docs/build-memory/DEFERRALS.md`.

```mermaid
flowchart LR
    P1["Phase 1: Core Foundation\nT1–T6 (COMPLETE)"] --> P2["Phase 2: Voice MVP\nT7–T12 (COMPLETE)"]
    P2 --> P3["Phase 3: Daily Driver Pro\nT13–T18 (COMPLETE)"]
    P3 --> P4["Phase 4: Web, OAuth2 & OS\nT19–T24 (COMPLETE)"]
    P4 --> P5["Phase 5: Knowledge Engine\nT25–T28 (COMPLETE)"]
    P5 --> P6["Phase 6: Automation Studio\nT29–T32 (COMPLETE)"]
    P6 --> P7["Phase 7: Speaker ID, DevTools & SDK\nT33–T36 (COMPLETE)"]
```

---

## Phase 1 — Core Foundation & Clap Wake (`T1`–`T6`) — **COMPLETE**

> **Goal:** Running Tauri v2 Iron Man Holo HUD, isolated Rust-to-Python worker supervision, calibrated *prok-prok* wake engine, and full GUI Settings.

| Ticket | Owner Module | Scope | Status |
| :--- | :--- | :--- | :--- |
| `T1` | root, `docs/build-memory/` | Workspace, Git, Python env, Tauri deps, `docs/build-memory/` ledger | **Complete** |
| `T2` | `workers/audio_wake/`, `workers/common/` | Python `audio_wake` worker (TDD): paths, NDJSON RPC, DSP, 13-dim MFCC, double-clap, loopback guard, 3-step trainer, audio I/O | **Complete** |
| `T3` | `src-tauri/crates/jarvis-core/` | Rust `jarvis-core` library (TDD): paths, `settings.sqlite` WAL, `jarvis.db` FTS5, IPC, `WorkerSupervisor` crash recovery, telemetry, Win32 `prev_hwnd` | **Complete** |
| `T4` | `src-tauri/` | Tauri v2 desktop binary: arc-reactor icons, System Tray (green/cyan/gray), `Ctrl+Alt+Space`, frameless transparent HUD | **Complete** |
| `T5` | `src/` | Vanilla TS/CSS Iron Man Holo HUD: 60fps Arc Ring FFT, Command Deck, 3-step Clap Trainer, Workers/Log, Settings, Toasts/Confirm | **Complete** |
| `T6` | `scripts/`, `README.md` | `dev_bridge.py`, `verify.sh`, Windows PowerShell setup/build scripts, live browser HUD audit, 2-pass self-review | **Complete** |

---

## Phase 2 — Functional Voice MVP (`T7`–`T12`) — **COMPLETE**

> **Milestone Reached:** **True Hands-Free Voice MVP** — Clap 2x → speak natural Indonesian/English → `2.0s` visual countdown → offline transcription → zero-LLM 3-layer intent routing + chained commands + 10-item context memory + offline TTS + `"tutup"` dismiss.

| Ticket | Owner Module | Detailed Deliverables | Status |
| :--- | :--- | :--- | :--- |
| `T7` | `workers/stt_parser/vad.py` | **Silero VAD ONNX + 2.0s Silence State Machine:** `SileroVadSession` (`onnxruntime` + RMS/ZCR fallback), `2.0s → 0.0s` silence countdown streaming, speech-resume timer reset, `0.4s` no-speech guard, `Enter` instant flush, `Esc` abort | **Complete** |
| `T8` | `workers/stt_parser/transcriber.py` | **Hot-Standby Offline STT:** `OfflineTranscriber` (`faster-whisper` INT8 warm-load path + deterministic acoustic/fixture fallback, shared-mic contention guard), rolling `0.8s` interim preview + locked final transcript, `no_speech_prob >= 0.75` guard | **Complete** |
| `T9` | `workers/stt_parser/parser.py` & `intents_dataset.json` | **3-Layer Zero-LLM Intent Engine:** Layer 1 Exact Regex/Rules → Layer 2 Fuzzy (`rapidfuzz` or pure-Python Damerau-Levenshtein + token-sort) → Layer 3 TF-IDF + Softmax Logistic Regression (`sklearn` or pure-NumPy, `<1 ms`), Top-3 disambiguation under `0.65` confidence | **Complete** |
| `T10` | `workers/stt_parser/slots.py` & `context.py` | **Natural ID/EN Slot Extractor + 10-Item Context Stack + Chained Splitter:** Time/date (*"besok jam 3 sore"*, *"20 menit lagi"*), URL, path, app alias, ordinal (*"nomor dua"*), `#tags`; resolves *"ini"*, *"itu"*, *"yang tadi"*; splits `"terus/lalu/kemudian/sama/dan"`; multi-turn missing slot prompts | **Complete** |
| `T11` | `workers/stt_parser/tts.py`, `worker.py`, `src-tauri/` | **Offline TTS + SFX + Worker Integration:** Piper TTS / Windows SAPI5 / headless buffer, `tts.interrupt` on clap re-trigger, mute sync, registered in `WorkerSupervisor` & `dev_bridge.py` | **Complete** |
| `T12` | `src/`, `workers/common/dispatcher.py` | **Voice Loop UX & Undo Engine:** Live `2.0s → 0s` silence countdown ring on ArcVisualizer, interim dim → final transcript bar, chained step pill (`Step 1/2`), Top-3 suggestion chips, slot-filling bar, `"batalin tadi"` / 1-click Undo | **Complete** |

---

## Phase 3 — Daily Driver Productivity & Vision (`T13`–`T18`) — **COMPLETE**

> **Milestone Reached:** **Offline Productivity Powerhouse** — Persistent reminders, Markdown notes + FTS5, 500-cap clipboard vault, 2-mode screenshots, dual Vault + zero-LLM "Ask File", Word `.docx` 4 templates, safe `SendInput` Auto-Type (`Esc` kill-switch), `Windows.Media.Ocr`, QR scanner, and detached Sticky Holo cards.

| Ticket | Owner Module | Detailed Deliverables | Status |
| :--- | :--- | :--- | :--- |
| `T13` | `workers/productivity/reminders.py` & `notes.py` | **Persistent Reminders & Markdown Notes:** UTC ISO-8601 SQLite scheduler with recurring rules (`DAILY`/`WEEKLY`/`INTERVAL`) & missed-reminder boot catch-up; Markdown notes in `Vault/notes/` + FTS5 + `#tags` + append & trash undo | **Complete** |
| `T14` | `workers/productivity/clipboard.py` & `screenshot.py` | **Clipboard Watcher (500 Cap) & 2-Mode Screenshot:** Hash dedupe, pin retention on eviction, regex + password-manager window secret skip; Full & Drag Region screenshot (`150 ms` HUD hide → `mss`/`dxcam` → `Vault/screenshots/` → clipboard/card) | **Complete** |
| `T15` | `workers/productivity/vault.py` & `ask_file.py` | **Dual File Indexer & Zero-LLM "Ask File":** Indexes `Vault/` + read-only user folders (`Downloads`/`Documents`/`Desktop`) + optional `es.exe`; lazy `PyMuPDF`/`python-docx`/`PIL` preview, regex search, TF-IDF top keywords, `Vault/trash/` undo | **Complete** |
| `T16` | `workers/productivity/docx_gen.py` & `autotype.py` | **Word `.docx` Generator & Safe `SendInput` Auto-Type:** 4 templates (`rapat`, `laporan`, `surat`, `tabel`); `prev_hwnd` focus check/restore, `VK_RETURN` + `KEYEVENTF_UNICODE`, `Esc` kill-switch, mandatory confirm `>100` chars | **Complete** |
| `T17` | `workers/vision/ocr.py` & `qr.py` | **OCR ("Baca Layar") & QR Scanner:** `Windows.Media.Ocr` via WinRT/PowerShell + injectable test backend; `zxing-cpp` / `cv2.QRCodeDetector.detectAndDecodeMulti()` multi-QR + `qrcode` generator + shortener/suspicious URL warnings | **Complete** |
| `T18` | `src/` (`deckView`, `regionSelector`, `toastManager`, `main.ts`) & `src-tauri/` | **Interactive Floating Cards, Region Modal & Sticky Holo:** Drag-out file cards, `[1][2][3]` selection, `regionSelector.ts` drag-region overlay, custom Reminder Toasts (Snooze 5m/15m/1j, Selesai), detached `sticky-*` Tauri window + browser Sticky Dock | **Complete** |

---

## Phase 4 — Web, OAuth2, Analytics, OS Controls & Packaging (`T19`–`T24`) — **COMPLETE (Rust/Hardware Deferred)**

> **Milestone Reached:** **Full Web + OAuth2 + OS Control Suite** — Zero-AI web search/fetch/status monitor, DPAPI-encrypted Google Calendar/Docs & Spotify OAuth2, YouTube search, CSV/JSON/Diff/Hash analytics, Windows OS controls, and Macro Builder.

| Ticket | Owner Module | Detailed Deliverables | Status |
| :--- | :--- | :--- | :--- |
| `T19` | `workers/web_oauth/web_tools.py` | **Web Status Monitor, Fetch & Zero-AI Search:** Scheme validation (`http/https`), `5 MB` cap, `5`-redirect bound, HTTP/latency/DNS/SSL expiry + `web_monitors` alerts; `httpx` + `trafilatura`/`beautifulsoup4` export (MD/CSV/JSON/DOCX); DuckDuckGo/SearXNG/GCSE 5-card search | **Complete** |
| `T20` | `workers/web_oauth/oauth_dpapi.py`, `google_calendar.py`, `google_docs.py` | **Windows DPAPI Token Vault + GCal & GDocs OAuth2:** 64-bit safe `CryptProtectData`/`CryptUnprotectData` (+ Fernet fallback) in `data/oauth.vault`, PKCE loopback flow, `OAuthReconnectRequired` handling, full GCal & GDocs CRUD | **Complete** |
| `T21` | `workers/web_oauth/spotify.py` & `youtube.py` | **Spotify Web API OAuth2 & YouTube Search:** Spotify search/play/pause/next/prev/volume/now-playing; YouTube `yt_dlp` / `httpx` initialData scraper returning `[1][2][3]` thumbnail/duration cards | **Complete** |
| `T22` | `workers/productivity/analytics.py`, `win_controls.py`, `macros.py` | **Local Analytics, Windows Controls & Macros:** CSV/XLSX stats + mini-chart series, text stats, JSON formatter, unified diff, SHA-256/MD5 hash; Start Menu `.lnk`/`.exe` indexer, aliases, `pycaw` volume/mute, brightness, lock/sleep, Wi-Fi/BT, timer/stopwatch, `psutil` kill-process, multi-step macros | **Complete** |
| `T23` | `workers/common/dispatcher.py`, `src-tauri/` | **Unified Command Dispatcher & Tauri Packaging Prep:** 9-slot `WorkerSupervisor` + `dispatcher_worker.py`, `verify-windows.ps1`, `setup-windows.ps1`, `build-windows.ps1`, `workers/pyproject.toml`, `requirements-windows.txt` | **Complete** |
| `T24` | `scripts/`, `docs/build-memory/DEFERRALS.md` | **Windows Verification & Hardware Release Checklist:** Python + Frontend + Playwright E2E verified on Windows; `cargo test`/`cargo check`/NSIS installer & physical WASAPI/Win32 checks tracked in `DEFERRALS.md` (no `cargo` on host) | **Complete (Rust/Hardware Deferred)** |

---

## Phase 5 — Local Knowledge Graph & Hybrid Semantic RAG (`T25`–`T28`) — **COMPLETE**

> **Milestone Reached:** **Zero-LLM Second Brain** — Automatic Vault chunking, hybrid BM25 + NumPy SVD semantic search with RRF, extractive QA with exact file/line citations, wiki-link/`#tag` knowledge graph, duplicate detector, and HUD Knowledge Explorer.

| Ticket | Owner Module | Detailed Deliverables | Status |
| :--- | :--- | :--- | :--- |
| `T25` | `workers/knowledge/chunker.py` & `retriever.py` | **Semantic Chunker & Hybrid BM25 + SVD RAG:** `~350`-word overlapping chunker (`md`, `txt`, `csv`, `json`, `docx`, `pdf`), `knowledge_fts` BM25 + pure-NumPy truncated SVD dense vectors in `knowledge_vectors` (`CASCADE DELETE`), Reciprocal Rank Fusion (`k=60`) | **Complete** |
| `T26` | `workers/knowledge/extractive_qa.py` | **Zero-LLM Extractive QA with Citations:** Sentence scoring across top-K chunks by query term overlap, BM25 proximity, and position weight; synthesizes answer + clickable `[1][2]` citations (`file_path`, `line_ref`, snippet) | **Complete** |
| `T27` | `workers/knowledge/graph.py` & `watcher.py` | **Knowledge Graph & Smart Duplicate Detector:** Parses `[[wiki-links]]`, `#tags`, and shared entities into `knowledge_links` (adjacency graph + backlinks); `watchdog` + `scan_once()` indexer + SHA-256 exact & MinHash/Jaccard (`>= 0.85`) duplicate detection | **Complete** |
| `T28` | `src/components/knowledgeView.ts`, `workers/knowledge/worker.py` | **HUD Knowledge Explorer:** Dedicated `Knowledge` tab with hybrid search, extractive QA answer box & citation jump to Ask File, interactive SVG backlink graph, duplicate scanner, and 1-click Vault re-index | **Complete** |

---

## Phase 6 — Proactive Automation Studio, Focus Shield & DAG Flows (`T29`–`T32`) — **COMPLETE**

> **Milestone Reached:** **Deterministic Desktop Automation Studio** — Proactive OS/window/resource trigger rules, Focus Shield Pomodoro with distraction tracking, live workspace snapshots, and conditional DAG workflow engine.

| Ticket | Owner Module | Detailed Deliverables | Status |
| :--- | :--- | :--- | :--- |
| `T29` | `workers/automation/triggers.py` | **Proactive Context Triggers:** Evaluates `automation_rules` (`active_window`, `cpu_gt`, `ram_gt`, `battery_lt`, `idle_s`, `schedule_cron`, `clipboard_regex`) with per-rule cooldowns and emits `automation.triggered` | **Complete** |
| `T30` | `workers/automation/focus.py` & `workspaces.py` | **Focus Shield Pomodoro & Workspace Snapshots:** `idle → focus → short_break → long_break` state machine (`focus.tick`), distraction counter, non-critical toast shield, `focus_sessions` DB log; captures & restores visible apps/URLs (`workspace_snapshots`) | **Complete** |
| `T31` | `workers/automation/dag.py` & `worker.py` | **DAG Workflow Engine:** Multi-node execution (`command`, `condition`, `delay`, `notify`, `set_var`), `{{vars.*}}` / `{{prev.*}}` interpolation, cycle detection on save, execution trace stored in `workflow_runs` (pruned to latest 200 rows) | **Complete** |
| `T32` | `src/components/automationView.ts`, `telemetryStrip.ts` | **HUD Automation Studio:** Compact 4-sub-tab Studio (`Focus & Pomodoro`, `Workspaces`, `Rules & Macros`, `DAG Flows`) + live Focus timer pill in telemetry strip | **Complete** |

---

## Phase 7 — Speaker Verification, DevTools, Sandboxed Skills SDK & E2E Audit (`T33`–`T36`) — **COMPLETE**

> **Milestone Reached:** **Hardened Extensible JARVIS Zero** — Acoustic MFCC speaker verification, additive multi-gesture slots, local developer command center, capability-sandboxed `skills/` SDK, and 77-check live Playwright Chromium E2E audit.

| Ticket | Owner Module | Detailed Deliverables | Status |
| :--- | :--- | :--- | :--- |
| `T33` | `workers/audio_wake/speaker_id.py` & `gestures.py` | **Acoustic Speaker ID & Multi-Gesture Slots:** 13-dim MFCC + delta-MFCC cosine voiceprint (`speaker_profiles` / `speaker_profile.json`, impostor rejection); additive `triple_clap` (`<= 900 ms`) & `snap_pair` (`2–6 kHz`) emitting `gesture.detected` while preserving `<150 ms` `clap.detected` | **Complete** |
| `T34` | `workers/devtools/` (`git_tools.py`, `sys_tools.py`, `worker.py`) | **Local Developer Command Center:** Safe `shell=False` `git status`/`log`/`diff`/`branch` (5s timeout, 64 KB cap), listening TCP/UDP ports + top processes (`psutil`), log tailer, and confirmation-gated canonical script runner | **Complete** |
| `T35` | `workers/common/plugin_sdk.py`, `skills/quick_calc/`, `skills/password_gen/` | **Capability-Sandboxed Plugin SDK & Bundled Skills:** Manifest validation & `ALLOWED_PERMISSIONS` allowlist enforcement (`fs.vault_read`, `fs.vault_write`, `net.http`, `os.clipboard_read`, `os.notify`), SQLite `skill_registry`; bundled `quick_calc` (AST math/unit converter) & `password_gen` (CSPRNG `secrets`) | **Complete** |
| `T36` | `src/components/devtoolsView.ts`, `scripts/audit_hud_e2e.py` | **HUD Dev & Skills Center + Live Browser E2E Audit:** 4-sub-tab `Dev & Skills` view (`Git & Ports`, `Logs & Runner`, `Skills SDK`, `Speaker ID`) + automated Playwright Chromium audit (`1440×900` & `900×640`, 77/77 checks, 0 console/page/HTTP errors) | **Complete** |
