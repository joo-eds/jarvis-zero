# Architecture Decision Records — JARVIS Zero

## ADR-001: Tauri v2 (Rust + WebView2) Core + Isolated Python Skill Workers
- **Context:** Q1–Q3 require a high-craft *Iron Man Holo* UI, hot-standby responsiveness (200–400 MB RAM budget), auto-start tray operation, and modular process isolation so a crashing skill never kills the assistant.
- **Decision:** Run the daemon, tray, global hotkey, telemetry, and SQLite layer inside Rust/Tauri v2 (`jarvis-core` + `src-tauri`). Run domain workers (`audio_wake`, `stt_parser`, `productivity`, `vision`, `web_oauth`, `knowledge`, `automation`, `devtools`) plus `dispatcher` as separate supervised Python subprocesses.
- **Consequences:** Native OS control and low shell memory overhead in Rust; rapid DSP, STT, DOCX, OCR, RAG, and web library ecosystem in Python; bounded auto-restart isolation in `WorkerSupervisor`.

## ADR-002: NDJSON JSON-RPC 2.0 Over Stdio
- **Context:** Workers must communicate bidirectionally with both the Rust daemon and the dev preview bridge without opening listening ports on the host machine.
- **Decision:** Line-delimited JSON-RPC 2.0 (`stdin` requests, `stdout` responses/notifications, `stderr`-only logging via `log_stderr`). No `print()` statements allowed on `stdout` anywhere inside `workers/` runtime packages or `skills/`.
- **Consequences:** Zero local port conflicts, easy subprocess integration testing, strict framing, deterministic shutdown on `shutdown` / EOF via `JsonRpcServer.stop_event`.

## ADR-003: Pure NumPy DSP Gate + 13-dim MFCC Double-Clap Detector
- **Context:** Q11–Q13 and Q20 require recognizing a user's trained double-clap ("prok prok") while rejecting desk thuds, sustained speech/music, loud speaker playback, and variable room noise — with zero LLM/cloud dependencies.
- **Decision:** Implement a pure NumPy pipeline:
  1. Adaptive ambient noise floor tracking (slow attack / gentle decay so impulses do not inflate baseline).
  2. Transient onset gate (fast attack, short duration ~50–150 ms, low pre-onset energy).
  3. Spectral band ratio (`1–4 kHz` energy / total energy) to reject low-frequency desk thuds.
  4. 26-band Mel filterbank (300–7600 Hz) + log-power + DCT-II yielding an L2-normalized 13-dim MFCC fingerprint matched by cosine similarity against `clap_profile.json`.
  5. Double-clap interval window `150–650 ms`, cooldown `1500 ms`, and WASAPI loopback suppression factor.
- **Consequences:** Zero heavy ML runtime or C++ compiler requirements for Phase 1; works identically across Linux/Windows tests and live mic; sub-millisecond per-frame processing.

## ADR-004: Capture `prev_hwnd` Before HUD Focus Steal
- **Context:** Q46 demands the HUD always grabs keyboard focus on summon; Q58 requires Auto-Type (`SendInput`) to type into the previously focused application.
- **Decision:** Capture `GetForegroundWindow()` into `AppState.prev_hwnd` **before** showing/focusing the Tauri HUD window. On Linux builds, expose the same interface with a safe no-op stub.
- **Consequences:** Guarantees clean focus restoration before `SendInput` keystroke simulation.

## ADR-005: Hybrid Local Storage (SQLite WAL + FTS5 + Vault Folder + Windows DPAPI)
- **Context:** Q5, Q6, Q10, and Q51–Q78 demand fast full-text search, crash-safe reminders, GUI-driven configuration, knowledge vectors, automation logs, and easily browsable local files without cloud sync.
- **Decision:** Keep all settings in `config/settings.sqlite` (WAL), structured metadata/indexes/logs/RAG/DAG tables in `data/jarvis.db` (WAL + FTS5 virtual tables + `busy_timeout=5000` + `foreign_keys=ON`), clap/speaker fingerprints in `config/{clap,speaker}_profile.json`, user files under `Vault/{notes,screenshots,docs,clips,exports,trash}`, and OAuth2 refresh tokens in `data/oauth.vault` encrypted via Windows DPAPI.
- **Consequences:** Single canonical DDL in `workers/common/db_schema.py` mirrored in `src-tauri/crates/jarvis-core/src/db.rs` prevents schema drift and keeps all writes crash-safe.

## ADR-006: Anti-Slop Obsidian-Navy Aerospace Holo UI (Vanilla TS + CSS)
- **Context:** Q41 requests *True Iron Man Holo* (grid, arc ring, chamfer/hex corners, cyan-blue glow). `anti-slop-design` prohibits purple/indigo AI blobs, raw emoji icons, duplicate metrics, vanity stats, and sluggish animations.
- **Decision:** Deep obsidian-navy translucent surfaces (`rgba(5,10,16,0.90)`), electric cyan `#00e5ff` & steel blue `#38bdf8` accents, `clip-path` chamfered corners, crisp `1.65px` stroke inline SVGs (`icons.ts`), max 2 fonts (`Space Grotesk` + `JetBrains Mono` with `tabular-nums`), compact sub-tabs on dense views (`Automation`, `Dev & Skills`), 8-state buttons, `0ms` high-freq transitions, `140ms cubic-bezier(0.23,1,0.32,1)` standard transitions, `:active scale(0.97)`, and `requestAnimationFrame` cancellation when hidden.

## ADR-007: Live Verification via `dev_bridge.py` + Playwright E2E Audit
- **Context:** Automated headless browser verification must exercise the real Python worker fleet and SQLite database both on Linux CI and Windows dev hosts.
- **Decision:** `scripts/dev_bridge.py` (FastAPI + WebSocket) supervises the exact same Python workers and `CommandDispatcher` as the Tauri daemon, enabling `scripts/audit_hud_e2e.py` (Playwright Chromium) to verify all 7 HUD views, sub-tabs, modals, and Sticky Holo mode at `1440×900` and `900×640` with zero console/page/HTTP errors.

## ADR-008: Phase 2 Pure-NumPy 3-Layer NLP & Deterministic VAD with Optional Fast-Path Accelerators
- **Context:** Python 3.14 Windows environments may not have C-extension wheels pre-installed for `faster-whisper`, `rapidfuzz`, or `scikit-learn`, yet the zero-LLM voice/intent pipeline (`stt_parser`) must always achieve `<5 ms` latency, `>=95%` bilingual ID/EN accuracy, and `2.0s` VAD countdown reliability offline.
- **Decision:** Implement dual-path engines in `workers/stt_parser/`:
  1. `SileroVadSession` uses `onnxruntime` + `models/silero_vad.onnx` when cached and falls back deterministically to calibrated RMS + zero-crossing energy detection with identical `2.0s` countdown, `0.4s` no-speech guard, and `Enter`/`Esc` semantics.
  2. `OfflineTranscriber` uses `faster-whisper` INT8 when installed & model cached, with a deterministic acoustic/WAV-fixture adapter and short-lived shared-mic capture (never opening a competing standby stream against `audio_wake`).
  3. `ThreeLayerParser` chains `RegexRuleEngine` → `FuzzyMatcher` (`rapidfuzz` when available, else pure-Python Damerau-Levenshtein + token-sort) → `TfIdfLogRegClassifier` (`sklearn` when available, else pure-NumPy char 3–5 + word 1–2 n-gram TF-IDF + softmax Logistic Regression trained on `intents_dataset.json` in `<50 ms`, inference `<1 ms`).
- **Consequences:** Zero build-tool fragility on Python 3.14, `<5 ms` deterministic classification, and automatic upgrade when optional accelerator packages are present.

## ADR-009: Phase 3–4 Local Productivity, Vision & 64-bit Pointer-Safe DPAPI OAuth2 Vault
- **Context:** Daily productivity, OCR/QR, web intelligence, and Google/Spotify OAuth2 require strict safety guardrails, memory discipline within the `200–400 MB` hot-standby budget, and 64-bit Python `ctypes` safety on Windows.
- **Decision:**
  1. Lazily import heavy libraries (`fitz`, `docx`, `openpyxl`, `cv2`, `dxcam`) inside the handlers that use them and run low-frequency workers lazily in `dev_bridge.py`.
  2. Use canonical UTC ISO-8601 (`YYYY-MM-DDTHH:MM:SSZ`) for `reminders` so SQLite string comparisons (`due_at <= ?`) never suffer timezone skew.
  3. Enforce `prev_hwnd != 0 && prev_hwnd != self_hwnd`, `VK_RETURN` mapping for newlines, `Esc` polling kill-switch, and mandatory confirmation for `>100` char `autotype`.
  4. In `oauth_dpapi.py`, declare explicit `DATA_BLOB(ctypes.Structure)` and full `argtypes`/`restype` on `crypt32.CryptProtectData`, `crypt32.CryptUnprotectData`, and `kernel32.LocalFree` (`c_void_p`) so 64-bit Python 3.14 never truncates DPAPI pointers (with PBKDF2+Fernet fallback on non-Windows), and guard web fetches (`http/https` only, `5`-redirect cap, `5 MB` max body).
- **Consequences:** Eliminates 64-bit DPAPI segfaults, keeps idle RAM compact, and prevents SSRF/oversized downloads or unsafe auto-typing.

## ADR-010: Phase 5–7 BM25+SVD RAG, DAG Automation, Acoustic Speaker ID & Capability-Sandboxed Skills SDK
- **Context:** Extending JARVIS Zero with a Second Brain, desktop workflow automation, voiceprint verification, DevTools, and drop-in user skills must preserve the **zero-LLM / zero-API-key** invariant, `<150 ms` double-clap latency, and security boundaries.
- **Decision:**
  1. **Phase 5 (`knowledge`):** Combine SQLite `knowledge_fts` BM25 with pure-NumPy truncated SVD/LSA embeddings (`knowledge_vectors` with `ON DELETE CASCADE`) via Reciprocal Rank Fusion (`k=60`), plus deterministic sentence-scoring extractive QA with `[1][2]` citations, `[[wiki-links]]` + `#tags` graph, and SHA-256 / MinHash Jaccard (`>= 0.85`) duplicate detection.
  2. **Phase 6 (`automation`):** Run declarative trigger rules with cooldowns, Pomodoro Focus Shield, app/URL workspace snapshots, and a cycle-checked DAG workflow engine (`command`, `condition`, `delay`, `notify`, `set_var`) with `{{prev.*}}`/`{{vars.*}}` interpolation and `workflow_runs` pruning (`<= 200`).
  3. **Phase 7 (`audio_wake` + `devtools` + `plugin_sdk.py`):** Add 13-dim MFCC + delta-MFCC cosine speaker verification and strictly **additive** `triple_clap`/`snap_pair` events (`gesture.detected`) so `double_clap` still emits `clap.detected` in `<150 ms` with zero delay; enforce `shell=False`, timeouts, `64 KB` caps, and confirmation on `dev.run_script`; validate `skills/*/manifest.json` against `ALLOWED_PERMISSIONS` (`fs.vault_read`, `fs.vault_write`, `net.http`, `os.clipboard_read`, `os.notify`) and prohibit `eval()` in bundled skills.
- **Consequences:** Full cognitive, automation, and plugin extensibility with deterministic math and explicit security boundaries.

## ADR-011: Unified `CommandDispatcher` & Honest Rust/Cargo Toolchain Deferral
- **Context:** Browser preview (`dev_bridge.py`) and Tauri desktop (`src-tauri/src/commands.rs`) must execute identical macro expansion, 3-layer parsing, tiered safety confirmations, chained steps, and Undo semantics — while the current Windows verification host lacks `cargo`/`rustc`.
- **Decision:** Centralize all routing in `workers/common/dispatcher.py`, wrapped by `workers/common/dispatcher_worker.py` for Tauri Rust (`execute_command`, `undo_last_action`, `resolve_disambiguation`, `fill_command_slot`, `open_sticky_card` with `"windows": ["main", "sticky-*"]`) and invoked directly in-process by `scripts/dev_bridge.py`. When `cargo` is missing on PATH, `scripts/verify-windows.ps1` runs all 5 Python/Frontend checks strictly and emits a warning referencing `docs/build-memory/DEFERRALS.md` instead of fabricating Rust pass results.
- **Consequences:** Zero divergence between browser E2E and desktop command execution, and 100% honest reporting of Rust compile/hardware verification gaps.

## ADR-012: JARVIS Zero v2.0 — Real Offline Whisper STT, Semantic Local NLU, Multi-Cluster Clap, Full-Screen 70% Voice Circle UI & Simple Routines
- **Context:** Real-world usage exposed five critical friction points: (1) missing `faster-whisper` caused STT to fall back to hardcoded `"cek status"`, (2) rigid regex-only parsing missed colloquial Indonesian/English and basic OS controls, (3) single-centroid clap matching with tight distance/tempo thresholds rejected natural claps from varying distances, (4) a boxed `1140×720` 7-tab HUD felt cluttered and AI-slop, and (5) raw 4-sub-tab DAG/JSON Automation forms were too complex.
- **Decision:** Keep the **100% full local, zero-LLM, zero-API-key** mandate and 8 isolated Python workers while upgrading every layer across M1–M5:
  1. **M1 (Real STT + Local Semantic NLU + Unified Tool Registry):** Make `faster-whisper` INT8 a core dependency with `ModelManager` background download (`tiny`/`base`/`small`/`medium`), remove the fake `"cek status"` fallback in favor of honest `model_not_ready` status, add `normalizer.py` (colloquial ID/EN + Whisper phonetic repair + phonetic folding), `tool_registry.py` (declarative Tier 1–3 tools + `skills/` ingestion), `semantic_nlu.py` (SQLite `nlu_corrections` self-learning memory + optional multilingual ONNX embeddings + TF-IDF/LR fallback), and expand `win_controls.py` with fuzzy app discovery, media, window snap, and relative volume/brightness adjustments.
  2. **M2 (Multi-Cluster Clap v2 + 6-Pair Trainer + Optional Wake Word):** Add Dynamic Gain Normalization in `dsp.py`, upgrade `ClapProfile` to v2 (`templates`, `template_labels`, `negative_templates` blacklist + keyboard burst guard + `120–850 ms` flexible tempo), redesign the trainer to 2s quiet + 6 varied pairs (2 near / 2 medium / 2 far) + optional 2s distracting noise capture, add `"Bukan tepukan"` (`audio.mark_false_trigger`), mic device hot-switching, and optional offline `wakeword.py`.
  3. **M3 (Full-Screen 70% Overlay + Fluid Voice Circle + Spatial Cards):** Resize Tauri window to full cursor monitor work area (`rgba(7,11,18,0.70)` frosted backdrop), replace permanent 7-tab sidebar/grid/chamfers with a centered organic canvas `VoiceCircle`, smooth typewriter response, adaptive 1/2/3/scroll large interactive floating cards (Folder SVG peek, Image Quick Look + OCR, Document badge, Media, Info) with hover Copy/Pin and drag-out, plus auto-listen on summon.
  4. **M4 (4-Menu Glass Drawer + Simple Routines + Onboarding):** Move all secondary views into a slide-over Glass Drawer with exactly 4 core menus (`Routines & Automation`, `Perpustakaan & File`, `Latih Tepukan`, `Pengaturan` with collapsible `Advanced / Pengembang`), replace 4-sub-tab raw DAG/JSON UI with 1-level `routines.py` presets + vertical block builder + natural-sentence creator, and add single-screen First-Run Onboarding with honest model download progress.
- **Consequences:** Full offline voice accuracy with zero fake responses, distance-tolerant clap detection with user-teachable false-trigger rejection, ultra-clean minimalist UX, and backward-compatible RPC/DB contracts across all 8 workers and Rust `jarvis-core`.

## ADR-013 — Non-Blocking Async Tauri Commands, Singleton Supervisor Bridge, Deadlock-Free STT Queue & Cyber-Vignette Rendering (v3.0)
- **Date:** 2026-12-31
- **Status:** Accepted
- **Context:** Real desktop logs (`%LOCALAPPDATA%\JarvisZero\data\jarvis.db`) revealed four root causes in v2.0: (1) synchronous `#[tauri::command]` handlers blocked the WebView2 UI thread (`Not Responding`) while `dispatcher_worker.py` spawned a duplicate hidden 8-worker pool (2× `faster-whisper-medium` RAM, dropping `focus.tick`/`win.timer_done` notifications); (2) `SharedMicCapture` ran Whisper inference and `stream.stop()` inside PortAudio's realtime callback under `self._lock` (deadlock!); (3) `tasks` CRUD, live timer tickers, smart web fallbacks, and Everything-CLI fallback were missing; (4) full-screen `backdrop-filter: blur(22px)` hurt WebView2 frame rate.
- **Decision:**
  1. Convert all blocking `#[tauri::command]` handlers to `async fn` using `tauri::async_runtime::spawn_blocking`, move `audio.set_fft_streaming` off the summon/hide path, expose a token-authenticated localhost HTTP bridge (`start_local_rpc_bridge`) inside `jarvis-core` so `dispatcher_worker.py` reuses the **single** Rust supervisor (`SupervisorHttpClient`), and lazy-spawn secondary workers (`vision`, `web_oauth`, `knowledge`, `devtools`).
  2. Decouple PortAudio's callback via a bounded `queue.Queue` + consumer thread with native sample-rate resampling, warm-load `faster-whisper` asynchronously on CPU INT8 by default, and release `self._lock` around final inference.
  3. Add persistent `tasks`, 1s `win.timer_tick`/`win.timer_done` loop, `WEB_SERVICE_URLS` + Registry App Paths + Everything-CLI fallback, and expand NLU to **69 intents / 2,623 utterances** with hybrid word (1–2) + char_wb (3–4) TF-IDF and `rapidfuzz`.
  4. Replace full-screen blur with a GPU-fast radial Cyber-Vignette, corner micro-reticles, Precision Cyber-Arc Voice Core (`DPR <= 1.5`), and zero-flicker 1s live clock DOM patching.
- **Consequences:** Responsive non-freezing HUD, >50% lower boot RAM/CPU, reliable `faster-whisper-medium` voice transcription, real-time ticking timers/Pomodoro/tasks, and zero new Cargo dependencies or LLM APIs.

---

## ADR-014 — Non-Blocking Mini-Batched Cached ONNX NLU, RAM-Aware Faster-Whisper OOM Auto-Fallback & Real-Mic VAD (v4.0)

- **Status:** Accepted (2026-12-31)
- **Context:** Live testing on the user's Windows 11 laptop (`~1.68 GB` free commit charge) uncovered 5 root causes:
  1. `OnnxSemanticMatcher` fed all ~2,600 utterances in a single ONNX batch, triggering `BFCArena` OOM crashes and blocking `stt_parser` startup for `6.7–26.9s` (causing `RPC timeout waiting for dispatcher.execute`).
  2. `faster-whisper-medium` (`~2.6 GB` commit needed) failed to allocate memory while `model_manager.status()` falsely reported `stt_ready: true`, rendering a misleading green `"Whisper medium"` pill.
  3. `SileroVadSession` used a `0.008` RMS hard floor and dropped idle audio frames, ignoring soft Realtek laptop speech (`0.002–0.004` RMS over a `0.00007` room floor) and clipping first syllables.
  4. `src-tauri/tauri.conf.json` used `"../skills/**/*": "skills/"`, flattening `quick_calc/` and `password_gen/` into one directory inside the NSIS installer.
  5. `psutil` calls raised `PdhAddEnglishCounterW failed` when Windows PDH counters were disabled.
- **Decision:**
  - Guard `OnnxSemanticMatcher` with Windows `GlobalMemoryStatusEx` commit check (`>= 1.6 GB`), disable ONNX CPU arena/mem-pattern, encode at most 4 shortest samples per intent in mini-batches of 8, persist normalized centroids in `intent_centroids_v4.npz` (SHA-256 keyed), and load asynchronously on a daemon thread (`async_onnx=True`).
  - Upgrade `FuzzyMatcher` to C++-accelerated `rapidfuzz.process.extract` with conditional `token_set_ratio` fallback for faster (`< 8 ms` avg) typo-tolerant Indonesian matching.
  - Detect host memory budget via `GlobalMemoryStatusEx` / `/proc/meminfo`; automatically fall back from `medium` OOM to smaller installed models or auto-download `faster-whisper-base` (~145 MB), expose `stt_loaded` / `stt_usable` / `stt_oom` / `memory_budget`, and render an honest 4-state HUD chip with 1-click recovery.
  - Tune `SileroVadSession` to `_noise_rms=0.0012` / `0.0022` RMS floor with a `0.48s` pre-roll deque, soft `force_flush` idle-buffer promotion (`peak >= 0.0015`), and `max_utterance_s=15s` / `max_idle_s=12s` safety caps.
  - Explicitly map `../skills/quick_calc/*` and `../skills/password_gen/*` in `tauri.conf.json`, guard every `psutil` call in `win_controls.py`, and add 6 everyday intents (`weather_check`, `stopwatch_*`, `password_gen`, `folder_open`).
- **Consequences:** `stt_parser` boot + `ping` dropped from `26.91s` to `1.80s` (15× faster) with zero `BFCArena` OOM crashes, honest STT readiness UI, reliable soft-speech capture, intact NSIS skills bundles, and 100% Zero-LLM / Zero-API-key compliance.
