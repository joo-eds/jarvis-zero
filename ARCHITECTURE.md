# ARCHITECTURE.md — System & Technical Architecture (Phases 1–7)

> Engineering specification for **JARVIS Zero** (Tauri v2 Rust Daemon + 8 Isolated Python Skill Workers + Central `CommandDispatcher` + Sandboxed `skills/` + 7-Tab Vanilla TS/CSS Iron Man Holo HUD).

---

## 1. High-Level Process Topology

```mermaid
flowchart TD
    subgraph WIN["Windows 10/11 Host OS"]
        MIC["Default Mic (WASAPI + Hot-Plug)"]
        SPK["Speaker Loopback (WASAPI)"]
        HWND["Foreground HWND & Cursor Monitor"]
        CLIP["Clipboard & Screen Capture"]
    end

    subgraph RUST["Rust Core Daemon (src-tauri + jarvis-core)"]
        TRAY["System Tray (Green / Cyan / Gray)"]
        HOT["Global Hotkey (Ctrl+Alt+Space)"]
        SUP["WorkerSupervisor (9 Slots, NDJSON + Auto-Restart)"]
        TEL["TelemetryCollector (sysinfo)"]
        DB[("SQLite WAL + FTS5\nsettings.sqlite & jarvis.db")]
        VAULT[("Local Vault/\nnotes, screenshots, docs, clips, exports, trash")]
    end

    subgraph HUD["Tauri WebView2 — Iron Man Holo HUD (src/)"]
        DECK["Command Deck + ArcVisualizer (60fps FFT + 2.0s VAD Ring)"]
        KNOW["Knowledge Explorer (BM25+SVD RAG, QA, Graph)"]
        AUTO["Automation Studio (Focus, Workspaces, Rules, DAG)"]
        DEV["Dev & Skills Center (Git/Ports, Logs, Skills, Speaker ID)"]
        WIZ["Clap Trainer (3-Step Wizard)"]
        WRK["Workers & Log (8 Workers + Action Log + Undo)"]
        SET["Settings (GUI Config + OAuth2 Status)"]
        STICKY["Detached Sticky Holo Windows (sticky-*) & Toasts"]
    end

    subgraph PY["Isolated Python Workers & Dispatcher (workers/)"]
        DISP["dispatcher (workers.common.dispatcher_worker)\nCommandDispatcher + PluginManager"]
        W1["audio_wake (Phase 1+7)\nDSP + 13-dim MFCC + Speaker ID + Gestures"]
        W2["stt_parser (Phase 2)\nSilero VAD 2s + Whisper/Acoustic STT + 3-Layer Parser + TTS"]
        W3["productivity (Phase 3+4)\nNotes, Reminders, Clipboard, Vault, DOCX, Auto-Type, Analytics, WinControls, Macros"]
        W4["vision (Phase 3)\nWindows.Media.Ocr + OpenCV/zxing-cpp QR"]
        W5["web_oauth (Phase 4)\nDPAPI oauth.vault, Web Monitor/Fetch/Search, GCal/GDocs/Spotify, YouTube"]
        W6["knowledge (Phase 5)\nChunker, BM25+SVD RRF Retriever, Extractive QA, Graph, Watcher/Dedupe"]
        W7["automation (Phase 6)\nProactive Triggers, Focus Pomodoro, Workspaces, DAG Engine"]
        W8["devtools (Phase 7)\nGit Status/Log/Diff, Ports/Processes, Log Tailer, Safe Script Runner"]
        SK["skills/ (quick_calc, password_gen)\nCapability-Sandboxed Drop-In Plugins"]
    end

    MIC --> W1
    SPK --> W1
    HWND --> RUST
    CLIP --> W3
    RUST <-->|"NDJSON JSON-RPC 2.0 (stdio)"| DISP
    RUST <-->|"NDJSON JSON-RPC 2.0 (stdio)"| PY
    DISP --> PY
    DISP --> SK
    RUST <-->|"Tauri IPC / Events"| HUD
    RUST <--> DB
    W3 <--> VAULT
    W6 <--> VAULT
```

---

## 2. Assistant Runtime State Machine

```mermaid
stateDiagram-v2
    [*] --> standby: App boots hidden in System Tray (Green)
    standby --> listening: Prok-Prok Valid / Ctrl+Alt+Space / Tray Click
    listening --> processing: Silero VAD 2.0s Silence / Enter / Submit
    listening --> stay_idle: Esc / No-Speech (<0.4s)
    processing --> confirming: Medium Risk (3s countdown) or High Risk (explicit Ya/Batal)
    processing --> stay_idle: Disambiguate (Top-3) / Slot-Filling Prompt / Safe Executed
    confirming --> stay_idle: Executed or Cancelled
    stay_idle --> listening: User speaks again or Prok-Prok Re-Trigger (Q16)
    stay_idle --> standby: "tutup" / "tidur" / "selesai" / "diam" / Close Button
```

---

## 3. Worker Isolation, NDJSON Contract & Lazy Lifecycle

Every Python worker runs as an isolated subprocess (`python -u -m workers.<domain>.worker`, plus `workers.common.dispatcher_worker`):
- **`stdin`:** Receives newline-delimited JSON-RPC 2.0 requests (`{"jsonrpc":"2.0","id":1,"method":"ping","params":{}}\n`).
- **`stdout`:** Emits **only** newline-delimited JSON-RPC 2.0 responses or async notifications. Zero `print()` calls are allowed anywhere in `workers/` runtime packages or `skills/` (enforced by AST audit in `verify.sh`, `verify-windows.ps1`, and `.github/workflows/ci.yml`).
- **`stderr`:** Exclusively for diagnostic logs via `workers.common.rpc.log_stderr(msg, worker=...)`.
- **Thread Shutdown Purity:** All `JsonRpcServer` instances expose `stop_event: threading.Event`. Background threads (`reminders`, `clipboard`, `focus`, `web_monitors`, `watchdog`) run as `daemon=True` and exit within `<100 ms` on `shutdown` or `stdin` EOF.
- **Crash Isolation & Lazy Hot-Standby Budget:** `WorkerSupervisor` (Rust) and `MultiWorkerSupervisor` (`scripts/dev_bridge.py`) isolate crashes per worker with bounded auto-restart (`restart_count`, `pid`, `uptime_s`, `last_error`). Heavy optional libraries (`PyMuPDF`, `python-docx`, `openpyxl`, `cv2`, `dxcam`) are imported lazily inside handlers, and low-frequency workers (`vision`, `web_oauth`, `devtools` in `dev_bridge.py`) support on-demand startup to stay within the `200–400 MB` hot-standby RAM budget.

### Registered Worker RPC Inventory (All 8 Workers + `dispatcher`)

| Worker | Phase | Key RPC Methods | Async Events |
| :--- | :--- | :--- | :--- |
| **`audio_wake`** | 1 + 7 | `ping`, `audio.get_status`, `audio.update_config`, `audio.set_muted`, `audio.set_fft_streaming`, `audio.inject_test_double_clap`, `audio.inject_test_thud`, `audio.inject_test_noise`, `audio.inject_test_triple_clap`, `audio.inject_test_snap_pair`, `trainer.{start,start_capture,finalize,start_live_test,cancel}`, `speaker.{enroll_sample,finalize,verify,get_status}`, `gesture.configure`, `shutdown` | `clap.detected`, `gesture.detected`, `audio.fft_frame`, `trainer.progress` |
| **`stt_parser`** | 2 | `ping`, `stt.{start_listening,feed_audio,flush_now,cancel,transcribe_wav,inject_utterance}`, `parser.{parse,resolve_disambiguation,fill_slot}`, `context.{push,list}`, `tts.{speak,interrupt,set_muted}`, `shutdown` | `vad.speech_start`, `vad.countdown`, `vad.no_speech`, `stt.interim`, `stt.final`, `tts.started`, `tts.stopped` |
| **`productivity`** | 3 + 4 | `ping`, `reminder.{create,list,snooze,complete,delete,check_due}`, `note.{create,append,search,list,delete}`, `clipboard.{add,list,search,pin,get_latest}`, `screenshot.capture`, `vault.{search,scan_folders,toggle_pin,soft_delete,restore}`, `ask_file.analyze`, `docx.generate`, `autotype.type_text`, `undo.execute`, `analytics.{csv_stats,text_stats,json_format,text_diff,file_hash}`, `win.{index_apps,list_aliases,set_alias,launch_app,set_volume,toggle_mute,set_brightness,lock,sleep,toggle_wifi,toggle_bluetooth,timer_start,timer_status,timer_cancel,stopwatch_start,stopwatch_stop,stopwatch_status,list_processes,kill_process,status}`, `macro.{create,list,delete,expand}`, `shutdown` | `reminder.due`, `clipboard.added` |
| **`vision`** | 3 | `ping`, `ocr.read_screen`, `qr.scan`, `qr.generate`, `shutdown` | — |
| **`web_oauth`** | 4 | `ping`, `oauth.{status,list,set_token,delete_token}`, `web.{check_status,monitor_add,monitor_list,monitor_remove,monitor_check_all,fetch_extract,search}`, `gcal.{list_events,create_event,update_event,delete_event}`, `gdocs.{search,read,append,create}`, `spotify.{search,play,pause,next,previous,volume,now_playing}`, `youtube.{search,get_stream}`, `shutdown` | `web.monitor_alert` |
| **`knowledge`** | 5 | `ping`, `knowledge.{index_vault,index_file,search,ask,graph,backlinks,find_duplicates,get_stats}`, `shutdown` | `knowledge.indexed` |
| **`automation`** | 6 | `ping`, `automation.{rule_create,rule_list,rule_toggle,rule_delete,evaluate_tick}`, `focus.{start,pause,resume,stop,status,tick,record_distraction}`, `workspace.{capture,restore,list,delete}`, `dag.{save,list,run,runs}`, `shutdown` | `automation.triggered`, `focus.tick` |
| **`devtools`** | 7 | `ping`, `dev.{git_status,git_log,git_diff,git_branch,ports,processes,tail_log,run_script}`, `shutdown` | — |
| **`dispatcher`** | 2–7 | `ping`, `dispatcher.{execute,undo,disambiguate,fill_slot}`, `shutdown` | — |

---

## 4. Core Deterministic Pipelines

### 4.1 Audio DSP, MFCC Double-Clap, Speaker ID & Additive Gestures (`workers/audio_wake/`)
- **Double-Clap (`<150 ms` preserved):** `16 kHz` mono float32 (`256`-sample frames) → `AdaptiveNoiseFloor` → transient onset peak gate → `1–4 kHz` spectral band ratio + duration + pre-onset energy (`dsp.py`) → 13-dim L2-MFCC cosine match against `clap_profile.json` → `150–650 ms` pair window & `1500 ms` cooldown + WASAPI loopback suppression (`clap_detector.py`).
- **Speaker Verification (`speaker_id.py`):** 13-dim MFCC + delta-MFCC mean/std embedding saved to `config/speaker_profile.json` / `speaker_profiles` table with calibrated cosine threshold for impostor rejection.
- **Additive Gestures (`gestures.py`):** `double_clap` always emits `clap.detected` immediately; `triple_clap` (3rd clap within `900 ms` when enabled) and `snap_pair` (`2–6 kHz` centroid) emit additive `gesture.detected` events without adding latency to `clap.detected`.

### 4.2 Zero-LLM Voice, VAD, 3-Layer Parser & Context (`workers/stt_parser/`)
- **VAD (`vad.py`):** `SileroVadSession` loads `models/silero_vad.onnx` via `onnxruntime` if present, with deterministic RMS + zero-crossing energy fallback. Runs `idle → speech_active → silence_countdown (2.0s → 0s) → finalized/aborted/no_speech`, enforcing `min_speech_s = 0.4s`, speech-resume reset, `Enter` instant flush, and `Esc` abort.
- **STT (`transcriber.py`):** Lazy/warm `faster-whisper` INT8 when cached + deterministic acoustic/fixture fallback. Never opens a competing standby mic stream (short-lived capture during `stt.start_listening` or `stt.feed_audio` relay).
- **3-Layer Parser (`parser.py` + `intents_dataset.json`):** Layer 1 `RegexRuleEngine` → Layer 2 `FuzzyMatcher` (`rapidfuzz` or pure-Python token-sort + Damerau-Levenshtein, `>= 78`) → Layer 3 `TfIdfLogRegClassifier` (`sklearn` or pure-NumPy char 3–5 + word 1–2 ngrams + softmax Logistic Regression, `<1 ms`). Confidence `< 0.65` emits `disambiguate: true` + `top_3`.
- **Slots & Context (`slots.py`, `context.py`):** Bilingual ID/EN time/date, URL, path, ordinal, `#tag`, and missing-slot validation; `ChainedSplitter` (`terus/lalu/kemudian/sama/dan`, preserving quotes/URLs) and 10-item FIFO `ContextStack` resolving `"ini"`, `"itu"`, `"yang tadi"`, `"barusan"`.

### 4.3 Productivity, Vision & Web/OAuth2 (`workers/productivity/`, `vision/`, `web_oauth/`)
- **Productivity P3 & P4:** Canonical UTC ISO-8601 reminders (`reminders.py`), Markdown notes + FTS5 + `Vault/trash/` undo (`notes.py`), 500-cap clipboard retaining pinned rows + password-manager/secret regex filtering (`clipboard.py`), 2-mode screenshot with caller `150 ms` HUD hide (`screenshot.py`), dual Vault + lazy `PyMuPDF`/`docx`/`PIL` Ask File TF-IDF/regex (`vault.py`, `ask_file.py`), 4 `.docx` templates (`docx_gen.py`), `SendInput` Auto-Type with `prev_hwnd` validation + `VK_RETURN` + `Esc` abort + `>100` char confirm (`autotype.py`), CSV/XLSX/JSON/diff/hash analytics (`analytics.py`), `pycaw`/Start Menu/OS controls (`win_controls.py`), and multi-step macros (`macros.py`).
- **Vision:** `Windows.Media.Ocr` via WinRT/PowerShell + injectable backend (`ocr.py`); `zxingcpp` / `cv2.QRCodeDetector.detectAndDecodeMulti()` + `qrcode` + shortener/HTTP/punycode/IP-literal warning (`qr.py`).
- **Web & OAuth2:** `http/https`-only URL guard, `5`-redirect max, `5 MB` streaming body cap (`web_tools.py`); 64-bit pointer-safe Windows DPAPI `CryptProtectData`/`CryptUnprotectData` (`DATA_BLOB` + `kernel32.LocalFree` `argtypes`/`restype`) + Fernet fallback storing `data/oauth.vault`, PKCE loopback, GCal/GDocs/Spotify CRUD (`oauth_dpapi.py`, `google_*.py`, `spotify.py`), and `yt_dlp`/HTML YouTube cards (`youtube.py`).

### 4.4 Knowledge RAG, Automation DAG, DevTools & Sandboxed Skills (`workers/knowledge/`, `automation/`, `devtools/`, `common/plugin_sdk.py`)
- **Knowledge (`workers/knowledge/`):** Overlapping `~350`-word semantic chunker (`chunker.py`), hybrid BM25 (`knowledge_fts`) + NumPy truncated SVD vectors (`knowledge_vectors` with `ON DELETE CASCADE`) merged via RRF (`k=60`, `retriever.py`), extractive sentence-scoring QA with `[1][2]` file/line citations (`extractive_qa.py`), `[[wiki-links]]` + `#tags` graph & backlinks (`graph.py`), and `watchdog` + SHA-256 / MinHash Jaccard `>= 0.85` duplicate scanner (`watcher.py`).
- **Automation (`workers/automation/`):** Declarative OS/resource triggers with cooldowns (`triggers.py`), Pomodoro/Focus Shield state machine (`focus.py`), app/URL workspace snapshots (`workspaces.py`), and cycle-checked DAG workflow execution with `{{prev.*}}`/`{{vars.*}}` interpolation (`dag.py`).
- **DevTools & Skills (`workers/devtools/`, `workers/common/plugin_sdk.py`, `skills/`):** Safe `shell=False` Git + `psutil` ports/processes + log tailer + confirmation-gated script runner; manifest discovery (`skills/*/manifest.json`) enforcing `ALLOWED_PERMISSIONS` (`fs.vault_read`, `fs.vault_write`, `net.http`, `os.clipboard_read`, `os.notify`), bundling `skills/quick_calc` (AST math/units) and `skills/password_gen` (CSPRNG `secrets`).

---

## 5. Central `CommandDispatcher` & Unified Bridge

Shared by both `scripts/dev_bridge.py` (browser mode) and `workers/common/dispatcher_worker.py` (Tauri Rust `execute_command`):
1. Expands `macros` trigger phrases; parses via `stt_parser` (`parser.parse`) into chained `steps[]`.
2. Returns `disambiguate` (`top_3`) or `slot_filling` (`missing_slots`, `slot_prompt`) when needed.
3. Enforces **Tiered Safety**:
   - `high`: `note_delete`, `vault_delete`, `gcal_delete`, `win_kill_process`, `win_lock`, `win_sleep`, `dev_run_script`, and `autotype` `> 100` chars.
   - `medium`: `autotype` (`<= 100` chars), `gcal_create`, `gdocs_create`, `gdocs_append`, `win_set_volume`.
4. Executes steps across workers & `PluginManager`, handles `hide_hud()` + `150 ms` settle for screenshots and `prev_hwnd` focus restoration for `autotype`, records `action_log.undo_state` (preventing double-undo), updates `context_stack` (cap 10) + `context_history` (pruned to 50 rows), and triggers `tts.speak`.

---

## 6. Local Storage & Encryption Layout

Resolved identically by `src-tauri/crates/jarvis-core/src/paths.rs` and `workers/common/paths.py` (`JARVIS_DATA_DIR`, `%LOCALAPPDATA%\JarvisZero\`, or `${XDG_DATA_HOME:-~/.local/share}/jarvis-zero/`):

| Path | Engine | Purpose & Schema |
| :--- | :--- | :--- |
| `config/settings.sqlite` | SQLite WAL | `settings` JSON (`JarvisSettings` including Phase 5–7 `focus_*`, `speaker_verify_enabled`, `triple_clap_*`, `proactive_rules_enabled`, `clipboard_poll_ms`) |
| `config/clap_profile.json` | JSON | Calibrated 13-dim MFCC centroid, noise floor, similarity threshold |
| `config/speaker_profile.json` | JSON | Phase 7 acoustic speaker voiceprint fallback/export |
| `data/jarvis.db` | SQLite WAL + FTS5 (`busy_timeout=5000`, `foreign_keys=ON`) | **Phase 1–4:** `notes`+`notes_fts`, `reminders`, `clipboard_items`+`clip_fts`, `file_index`+`file_fts` (with `file_ai`/`file_ad`/`file_au`), `action_log`, `macros`, `web_monitors`, `app_aliases`<br>**Phase 5:** `knowledge_chunks`+`knowledge_fts`, `knowledge_vectors` (`ON DELETE CASCADE`), `knowledge_links`<br>**Phase 6:** `automation_rules`, `focus_sessions`, `workspace_snapshots`, `workflows`, `workflow_runs` (pruned to 200)<br>**Phase 7:** `speaker_profiles`, `skill_registry`, `context_history` (pruned to 50) |
| `data/oauth.vault` | Windows DPAPI / Fernet fallback | Encrypted OAuth2 token bundle (`google_calendar`, `google_docs`, `spotify`) |
| `Vault/{notes,screenshots,docs,clips,exports,trash}/` | Native FS | User-browsable files + soft-delete trash for Undo |
| `skills/` | Drop-in Plugins | `quick_calc`, `password_gen`, plus custom user `skills/<id>/manifest.json` |

---

## 7. Focus Preservation (`prev_hwnd`), Dual-Mode Bridge & 7-Tab HUD (`src/`)

1. `commands::summon_hud()` calls `capture_foreground_hwnd()` **before** `win.show()` / `win.set_focus()` and centers `1140×720` HUD on `get_cursor_monitor_work_area()`.
2. `src/bridge/jarvisBridge.ts` routes automatically between Tauri IPC (`invoke`/`listen` with `execute_command` / `send_worker_rpc` / `open_sticky_card`) and `scripts/dev_bridge.py` (`/api/command`, `/api/confirm`, `/api/undo`, `/api/context`, `/api/disambiguate`, `/api/fill_slot`, `/api/worker/{name}/rpc`, `/api/skills*`, `/api/vault/sticky`, `/ws`).
3. **7 Navigation Views (`src/main.ts`):** `Command Deck` (`deckView.ts`), `Knowledge` (`knowledgeView.ts`), `Automation` (`automationView.ts`, 4 sub-tabs), `Dev & Skills` (`devtoolsView.ts`, 4 sub-tabs), `Clap Trainer` (`clapWizardView.ts`), `Workers & Log` (`workersView.ts`), and `Settings` (`settingsView.ts`), plus `regionSelector.ts`, `toastManager.ts`, and detached Sticky Holo windows (`?sticky=<id>` matching `src-tauri/capabilities/default.json` `"windows": ["main", "sticky-*"]`).
