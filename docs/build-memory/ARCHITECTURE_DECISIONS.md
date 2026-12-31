# Architecture Decision Records — JARVIS Zero

## ADR-001: Tauri v2 (Rust + WebView2) Core + Isolated Python Skill Workers
- **Context:** Q1–Q3 require a high-craft *Iron Man Holo* UI, hot-standby responsiveness (200–400 MB RAM budget), auto-start tray operation, and modular process isolation so a crashing skill never kills the assistant.
- **Decision:** Run the daemon, tray, global hotkey, scheduler, telemetry, and SQLite layer inside Rust/Tauri v2 (`jarvis-core` + `src-tauri`). Run domain workers (`audio_wake` in Phase 1; `stt_parser`, `productivity`, `vision`, `web_oauth` in Phases 2–4) as separate supervised Python subprocesses.
- **Consequences:** Native OS control and low shell memory overhead in Rust; rapid DSP, STT, DOCX, OCR, and web library ecosystem in Python; bounded auto-restart isolation in `WorkerSupervisor`.

## ADR-002: NDJSON JSON-RPC 2.0 Over Stdio
- **Context:** Workers must communicate bidirectionally with both the Rust daemon and the dev preview bridge without opening listening ports on the host machine.
- **Decision:** Line-delimited JSON-RPC 2.0 (`stdin` requests, `stdout` responses/notifications, `stderr`-only logging). No random print statements allowed on `stdout`.
- **Consequences:** Zero local port conflicts, easy subprocess integration testing, strict framing, deterministic shutdown on EOF/SIGTERM.

## ADR-003: Pure NumPy DSP Gate + 13-dim MFCC Double-Clap Detector
- **Context:** Q11–Q13 and Q20 require recognizing a user's trained double-clap ("prok prok") while rejecting desk thuds, sustained speech/music, loud speaker playback, and variable room noise — with zero LLM/cloud dependencies.
- **Decision:** Implement a pure NumPy pipeline:
  1. Adaptive ambient noise floor tracking (slow attack / gentle decay so impulses do not inflate baseline).
  2. Transient onset gate (fast attack, short duration ~50–150 ms, low pre-onset energy).
  3. Spectral band ratio (`1–4 kHz` energy / total energy) to reject low-frequency desk thuds.
  4. 26-band Mel filterbank (300–7600 Hz) + log-power + DCT-II yielding an L2-normalized 13-dim MFCC fingerprint matched by cosine similarity against `clap_profile.json`.
  5. Double-clap interval window `150–650 ms`, cooldown `1500 ms`, and WASAPI loopback suppression factor.
- **Consequences:** Zero heavy ML runtime or C++ compiler requirements for Phase 1; works identically on Linux tests and Windows live mic; sub-millisecond per-frame processing.

## ADR-004: Capture `prev_hwnd` Before HUD Focus Steal
- **Context:** Q46 demands the HUD always grabs keyboard focus on summon; Q58 (Phase 3) requires Auto-Type (`SendInput`) to type into the previously focused application.
- **Decision:** Capture `GetForegroundWindow()` into daemon state **before** showing/focusing the Tauri HUD window. On Linux builds, expose the same trait/interface with a safe no-op stub.
- **Consequences:** Guarantees clean focus restoration in Phase 3 without retrofitting summon logic later.

## ADR-005: Hybrid Local Storage (SQLite WAL + FTS5 + Vault Folder + Future DPAPI)
- **Context:** Q5, Q6, Q10, and Q51–Q55 demand fast full-text search, crash-safe reminders, GUI-driven configuration, and easily browsable local files without cloud sync.
- **Decision:** Keep all settings in `config/settings.sqlite` (WAL), structured metadata/indexes/logs in `data/jarvis.db` (WAL + FTS5 virtual tables), clap fingerprint in `config/clap_profile.json`, and user files under `Vault/{notes,screenshots,docs,clips,exports,trash}`. Reserve `data/oauth.vault` (encrypted with Windows DPAPI) for Phase 4 Google Calendar, Google Docs, and Spotify OAuth2 tokens.

## ADR-006: Anti-Slop Obsidian-Navy Aerospace Holo UI (Vanilla TS + CSS)
- **Context:** Q41 requests *True Iron Man Holo* (grid, arc ring, chamfer/hex corners, cyan-blue glow). `anti-slop-design` prohibits purple/indigo AI blobs, raw emoji icons, duplicate metrics, vanity stats, and sluggish animations. `web-app-development` specifies Vanilla CSS without Tailwind.
- **Decision:** Deep obsidian-navy translucent surfaces (`rgba(5,10,16,0.90)`), electric cyan `#00e5ff` & steel blue `#38bdf8` accents, `clip-path` chamfered corners, crisp 1.5px stroke inline SVGs, max 2 fonts (`Space Grotesk` + `JetBrains Mono` with `tabular-nums`), strict 1-to-3 hierarchy, 8-state buttons, Emil Kowalski motion timings (`0ms` high-freq, `140ms cubic-bezier(0.23,1,0.32,1)`, `:active scale(0.97)`), and `requestAnimationFrame` cancellation when hidden/idle.

## ADR-007: Live Verification via `dev_bridge.py` on Linux VM
- **Context:** This development VM runs Linux without a physical microphone, GUI monitor, or Windows Win32/WebView2 runtime.
- **Decision:** Provide `scripts/dev_bridge.py` (FastAPI + WebSocket) hosting the exact same Python `audio_wake` worker and SQLite files so the browser subagent can verify real end-to-end HUD behavior and visual polish at `1440x900`, while explicitly tracking Windows-only runtime checks in `DEFERRALS.md`.
