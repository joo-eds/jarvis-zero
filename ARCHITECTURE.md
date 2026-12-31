# ARCHITECTURE.md — System & Technical Architecture

> Detailed engineering specification for **JARVIS Zero** (Tauri v2 Rust Daemon + Isolated Python Skill Workers + Vanilla TS/CSS Iron Man Holo HUD).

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
        SUP["WorkerSupervisor (NDJSON + Auto-Restart)"]
        SCHED["Persistent Scheduler (Phase 3/4)"]
        TEL["TelemetryCollector (sysinfo)"]
        DB[("SQLite WAL + FTS5\nsettings.sqlite & jarvis.db")]
        VAULT[("Local Vault/\nnotes, screenshots, docs, clips, exports, trash")]
    end

    subgraph HUD["Tauri WebView2 — Iron Man Holo Frontend (src/)"]
        ARC["60fps Canvas Arc Ring FFT + 2.0s Countdown"]
        DECK["Command Deck + Hybrid Input + Vault Cards"]
        WIZ["3-Step Guided Clap Training Wizard"]
        WRK["Workers & Self-Diagnostics View"]
        SET["GUI Settings View"]
        PIN["Sticky Pinned Holo Cards & Custom Toasts"]
    end

    subgraph PY["Isolated Python Skill Workers (workers/)"]
        W1["audio_wake (Phase 1 — Active)\nNumPy DSP + 13-dim MFCC + Trainer"]
        W2["stt_parser (Phase 2 — Planned)\nFaster-Whisper INT8 + Silero VAD + 3-Layer Parser"]
        W3["productivity (Phase 3 — Planned)\nNotes, Reminders, Clipboard, Vault, DOCX, Auto-Type"]
        W4["vision (Phase 3 — Planned)\nWindows.Media.Ocr + zxing-cpp QR"]
        W5["web_oauth (Phase 4 — Planned)\nhttpx/trafilatura, yt-dlp, GCal/GDocs/Spotify OAuth2"]
    end

    MIC --> W1
    SPK --> W1
    HWND --> RUST
    CLIP --> W3
    RUST <-->|"NDJSON JSON-RPC 2.0 (stdio)"| PY
    RUST <-->|"Tauri IPC / Events"| HUD
    RUST <--> DB
    W3 <--> VAULT
```

---

## 2. Assistant Runtime State Machine

```mermaid
stateDiagram-v2
    [*] --> standby: App boots hidden in System Tray (Green)
    standby --> listening: Prok-Prok Valid / Ctrl+Alt+Space / Tray Click
    listening --> processing: Silero VAD 2.0s Silence / Enter (Phase 2) or Submit
    listening --> stay_idle: Esc / No-Speech (<0.4s)
    processing --> confirming: Medium Risk (3s countdown) or High Risk (explicit Ya/Batal)
    confirming --> stay_idle: Executed or Cancelled
    processing --> stay_idle: Safe Action Executed + Holo Card + SFX/TTS
    stay_idle --> listening: User speaks again or Prok-Prok Re-Trigger (Q16)
    stay_idle --> standby: "tutup" / "tidur" / "selesai" / "diam" / Close Button
```

---

## 3. Worker Isolation & NDJSON JSON-RPC 2.0 Contract

Every Python worker runs as an isolated subprocess launched by `jarvis_core::supervisor::WorkerSupervisor` (`python -u -m workers.<domain>.worker`):
- **`stdin`:** Receives newline-delimited JSON-RPC 2.0 requests (`{"jsonrpc":"2.0","id":1,"method":"ping","params":{}}\n`).
- **`stdout`:** Emits ONLY newline-delimited JSON-RPC 2.0 responses or async notifications (`{"jsonrpc":"2.0","method":"clap.detected","params":{...}}\n`).
- **`stderr`:** Exclusively for diagnostic logs (`[worker_name] ...`). Drained asynchronously by the supervisor; error lines populate `WorkerInfo.last_error`.
- **Crash Isolation & Recovery:** Monitor thread polls `try_wait()` every `250 ms`. On unexpected exit, marks worker `Crashed` and auto-restarts with exponential backoff (`200 ms → 5000 ms`), preserving HUD availability.

### Phase 1 `audio_wake` RPC Methods & Events
| Direction | Method | Purpose |
| :--- | :--- | :--- |
| Request | `ping` | Health check (`{"status":"ok","worker":"audio_wake"}`) |
| Request | `audio.get_status` | Mic status, mute flag, profile status, noise floor dB, trainer snapshot |
| Request | `audio.update_config` | Live-update sensitivity, interval min/max, cooldown, adaptive/loopback toggles |
| Request | `audio.set_muted` | Pause/resume audio processing |
| Request | `audio.set_fft_streaming` | Enable 32-band FFT frames while HUD is visible; disable when hidden |
| Request | `audio.inject_test_double_clap` / `_thud` / `_noise` | Deterministic synthetic waveform injection for TDD & headless UI testing |
| Request | `trainer.start` / `start_capture` / `finalize` / `start_live_test` / `cancel` | 3-step guided calibration wizard controls |
| Request | `shutdown` | Clean stream teardown and exit `0` |
| Event | `clap.detected` | `{timestamp_s, confidence, interval_ms, band_ratio_1k_4k, peak_db, similarity}` |
| Event | `audio.fft_frame` | `{bands[32], rms, db, noise_floor_db}` (~30 Hz when HUD visible) |
| Event | `trainer.progress` | Wizard phase updates (`noise_progress`, `noise_complete`, `capture_started`, `capture`, `profile_saved`, `live_test_started`, `live_test`, `cancelled`) |

---

## 4. Audio DSP & MFCC Double-Clap Pipeline (`workers/audio_wake/`)

```mermaid
flowchart LR
    MIC["16 kHz Mono Float32 Frames (256 samples / 16ms)"] --> NF["AdaptiveNoiseFloor\n(Slow spike-resistant alpha)"]
    MIC --> GATE["Onset Peak Gate\n(peak >= max(min_peak, ambient * sens))"]
    GATE --> WIN["280ms Rolling Ring + 105ms Decay Window"]
    WIN --> FEAT["extract_clap_features()\n1-4 kHz Band Ratio, Duration, Pre-Onset, 13-dim L2-MFCC"]
    FEAT --> LB{"WASAPI Loopback\nSuppression?"}
    LB -- Pass --> MFCC{"Profile Cosine\nSimilarity >= Threshold?"}
    MFCC -- Pass --> PAIR{"2nd Clap Interval\n150-650 ms & !Cooldown?"}
    PAIR -- Yes --> EVT["Emit clap.detected + 1500ms Cooldown"]
```

- **Why pure NumPy?** Zero C++ build friction, sub-millisecond per frame on CPU, identical deterministic behavior across Linux CI and Windows hosts.
- **Calibration Math (`trainer.py`):** Collects 75th-percentile ambient noise RMS, records `8×` valid double-clap pairs (16 clap MFCC vectors), computes unit L2 centroid, and sets `similarity_threshold = clip(mean_sim - max(0.12, 1.8 * std_sim), 0.65, 0.88)`.

---

## 5. Planned Phase 2 Zero-LLM Parser Pipeline (`workers/stt_parser/`)

```mermaid
flowchart LR
    AUDIO["Mic PCM"] --> VAD["Silero VAD ONNX (~2MB)\n2.0s Silence Countdown"]
    VAD --> STT["Faster-Whisper base/small INT8\n(Warm in RAM, Rolling Preview + Final)"]
    STT --> SPLIT["Chained Splitter\n(terus / lalu / kemudian / sama / dan)"]
    SPLIT --> L1["Layer 1: Exact Regex/Rules"]
    L1 -- Miss --> L2["Layer 2: rapidfuzz Fuzzy Match"]
    L2 -- Miss --> L3["Layer 3: TF-IDF + LogisticRegression (<1ms)"]
    L1 & L2 & L3 --> SLOTS["ID/EN Slot Extractor\n(Time, URL, Path, App, Ordinal)"]
    SLOTS --> CTX["10-Item Context Stack\n('ini', 'yang tadi', 'barusan')"]
    CTX --> EXEC["Tiered Safety Gate -> Worker Dispatch"]
```

---

## 6. Local Storage & Encryption Layout

Resolved identically by `src-tauri/crates/jarvis-core/src/paths.rs` and `workers/common/paths.py`:
- **Windows:** `%LOCALAPPDATA%\JarvisZero\`
- **Linux:** `${XDG_DATA_HOME:-~/.local/share}/jarvis-zero/`
- **Override (tests/dev):** `JARVIS_DATA_DIR`

| Path | Engine | Purpose |
| :--- | :--- | :--- |
| `config/settings.sqlite` | SQLite WAL | All GUI settings (`JarvisSettings` JSON, clamped/sanitized on write) |
| `config/clap_profile.json` | JSON | Trained 13-dim MFCC centroid, noise floor, calibrated similarity threshold |
| `data/jarvis.db` | SQLite WAL + FTS5 | `notes`+`notes_fts`, `reminders`, `clipboard_items`+`clip_fts`, `file_index`+`file_fts`, `action_log`, `macros`, `web_monitors`, `app_aliases` |
| `data/oauth.vault` | Windows DPAPI (Phase 4) | Encrypted local refresh tokens for Google Calendar, Google Docs, Spotify |
| `Vault/{notes,screenshots,docs,clips,exports,trash}/` | Native FS | Human-browsable files + soft-delete trash for Undo |
| `skills/` | Drop-in Plugins (Phase 4) | External skill manifests (`manifest.json`) & scripts |

---

## 7. Focus Preservation (`prev_hwnd`) & Multi-Monitor Strategy

1. User triggers summon via double-clap, `Ctrl+Alt+Space`, or System Tray click.
2. `commands::summon_hud()` calls `window_win::capture_foreground_hwnd()` **before** `win.show()` / `win.set_focus()`.
3. `window_win::get_cursor_monitor_work_area()` locates the display containing the mouse cursor and centers the `1140×720` Command Deck on that monitor.
4. HUD steals keyboard focus cleanly (`Q46`), enables FFT streaming, switches tray icon to Cyan, and emits `jarvis://summoned`.
5. In Phase 3, when Auto-Type (`"ngetik"`) runs, Rust calls `window_win::restore_foreground_hwnd(prev_hwnd)` + short settle delay (`~80 ms`) before sending Win32 `SendInput` keystrokes with an `Esc` kill-switch.

---

## 8. Dual-Mode Frontend Bridge (`src/bridge/jarvisBridge.ts`)

- **Desktop Mode (`window.__TAURI_INTERNALS__` present):** Uses `@tauri-apps/api` `invoke()` and `listen()` directly against the Rust daemon.
- **Browser Dev / CI Preview Mode:** Automatically connects via REST (`/api/*`) + WebSocket (`/ws`) to `scripts/dev_bridge.py`, which runs the exact same Python `audio_wake` worker subprocess and SQLite storage — enabling full end-to-end visual & browser verification on Linux VMs before building the Windows `.exe`.
