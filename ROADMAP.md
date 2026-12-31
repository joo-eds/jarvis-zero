# ROADMAP.md — Systematic 4-Phase Execution Plan (MVP → Full Max)

> Total systematic plan: **4 Phases · 24 Atomic Tickets (`T1`–`T24`)**  
> Designed so each ticket fits cleanly inside a single focused agent context without context rot (`SteveVitali/agent-skills` decomposition principle).

```mermaid
flowchart LR
    P1["Phase 1: Core Foundation\nT1–T6 (COMPLETE)\nTauri Holo HUD + Clap Wake"] --> P2["Phase 2: Voice MVP\nT7–T12 (NEXT)\nWhisper INT8 + VAD 2s + Parser 3-Lapis"]
    P2 --> P3["Phase 3: Daily Driver Pro\nT13–T18\nNotes, Reminders, Vault, OCR, QR, DOCX, Auto-Type"]
    P3 --> P4["Phase 4: Full Maximum v1.0\nT19–T24\nWeb, GCal/GDocs/Spotify OAuth2, Analytics, Macro, .exe"]
```

---

## Phase 1 — Core Foundation & Clap Wake (`T1`–`T6`) — **COMPLETE**

> **Goal:** Running Tauri v2 Iron Man Holo HUD, isolated Rust-to-Python worker supervision, calibrated *prok-prok* wake engine, and full GUI Settings.

| Ticket | Scope | Status |
| :--- | :--- | :--- |
| `T1` | Workspace, Git, `.venv`, Tauri deps, `docs/build-memory/` ledger | **Complete** |
| `T2` | Python `audio_wake` worker (TDD): DSP, 13-dim MFCC, double-clap, loopback guard, 3-step trainer, NDJSON RPC | **Complete** |
| `T3` | Rust `jarvis-core` library (TDD): paths, `settings.sqlite` WAL, `jarvis.db` FTS5, IPC, `WorkerSupervisor` crash recovery, telemetry, Win32 `prev_hwnd` | **Complete** |
| `T4` | Tauri v2 desktop binary: arc-reactor icons, System Tray (green/cyan/gray), `Ctrl+Alt+Space`, frameless transparent HUD | **Complete** |
| `T5` | Vanilla TS/CSS Iron Man Holo HUD: 60fps Arc Ring FFT, Command Deck, 3-step Clap Trainer, Workers/Log, Settings, Toasts/Confirm | **Complete** |
| `T6` | `dev_bridge.py`, `verify.sh`, Windows PowerShell setup/build scripts, live browser HUD audit, 2-pass self-review | **Complete** |

---

## Phase 2 — Functional Voice MVP (`T7`–`T12`) — **NEXT MILESTONE**

> **Milestone Reached:** **True Hands-Free Voice MVP** — Clap 2x → speak natural Indonesian/English → `2.0s` visual countdown → offline transcription → zero-LLM intent routing + chained commands + context memory + offline TTS + `"tutup"` dismiss.

| Ticket | Owner Module | Detailed Deliverables | Done Criteria |
| :--- | :--- | :--- | :--- |
| `T7` | `workers/stt_parser/vad.py` | **Silero VAD ONNX (~2 MB) + 2.0s Silence State Machine:** Speech start detection, `2.0s → 0.0s` silence countdown event streaming to Arc Ring, speech-resume timer reset, min duration `0.4s` no-speech guard, `Enter` instant flush, `Esc` abort | Pytest verifies clean speech capture, timer reset on pause-and-resume, cough/noise `<0.4s` rejection |
| `T8` | `workers/stt_parser/transcriber.py` | **Hot-Standby Faster-Whisper INT8 (`base`/`small`):** Warm load in RAM within `200–400 MB` budget, auto CPU INT8 / CUDA detection, rolling `0.8s` interim preview events + locked final transcript, `no_speech_prob` guard | Subprocess test transcribes fixture WAVs (ID+EN code-switching) in `<1s` and filters silence |
| `T9` | `workers/stt_parser/parser.py` | **3-Layer Zero-LLM Intent Engine:** Layer 1 Exact Regex/Rules → Layer 2 `rapidfuzz` typo/STT resilience → Layer 3 `scikit-learn` TF-IDF + LogisticRegression (`<1 ms`). Includes training dataset YAML/JSON for core intents | Pytest accuracy >= 95% on bilingual ID/EN benchmark set, latency `<5 ms`, low-confidence triggers Top-3 disambiguation |
| `T10` | `workers/stt_parser/slots.py` & `context.py` | **Natural ID/EN Slot Extractor + 10-Item Context Stack + Chained Splitter:** Time/date (*"besok jam 3 sore"*, *"20 menit lagi"*), URL, path, app alias, ordinal (*"nomor dua"*); resolves *"ini"*, *"itu"*, *"yang tadi"*; splits `"terus/lalu/kemudian/sama/dan"` | Pytest verifies multi-step chained queue, context resolution across 10 items, and multi-turn missing-slot prompt |
| `T11` | `workers/stt_parser/tts.py` & `worker.py` | **Offline TTS + SFX + Worker Integration:** Piper TTS local voice (fallback Windows SAPI5), subtle sci-fi SFX chimes, mute sync, clap-interrupt stops active TTS immediately, register `stt_parser` in `WorkerSupervisor` | Rust supervisor spawns both `audio_wake` and `stt_parser` simultaneously; `stt_parser` crash recovers cleanly |
| `T12` | `src/` HUD Phase 2 UI | **Voice Loop UX & Undo Engine:** Live outer `2.0s → 0s` silence ring on ArcVisualizer, interim dim → final crisp transcript bar, chained step progress indicator (`1/3`), Top-3 suggestion chips (click or say `"satu/dua/tiga"`), multi-turn slot prompt, `"batalin tadi"` Undo hook | Live browser audit passes 7-Axis Anti-Slop Gate + `./scripts/verify.sh` 100% green |

---

## Phase 3 — Daily Driver Productivity & Vision (`T13`–`T18`)

> **Milestone Reached:** **Offline Productivity Powerhouse** — Full daily notes, crash-safe reminders, clipboard vault, screenshots, floating drag-out & sticky pinned cards, OCR screen reader, QR scanner, Word `.docx` generation, and safe Auto-Type.

| Ticket | Owner Module | Detailed Deliverables | Done Criteria |
| :--- | :--- | :--- | :--- |
| `T13` | `workers/productivity/reminders.py` & `notes.py` | **Persistent Reminders & Markdown Notes:** SQLite daemon surviving sleep/reboot, recurring rules (*"setiap senin jam 8"*), missed-reminder boot alerts, custom Jarvis Toast (Snooze 5m/15m/1j, Selesai); Markdown files in `Vault/notes/` + FTS5 + auto `#tag` + quick append | Pytest verifies reboot catch-up, recurrence math, Markdown file write, and FTS5 recall |
| `T14` | `workers/productivity/clipboard.py` & `screenshot.py` | **Clipboard Watcher (500 Cap) & 2-Mode Screenshot:** Real-time text/URL/image/path capture, hash dedupe, pin protection, automatic skip for API keys/passwords/password managers; Full Screen & Drag Region screenshot (auto-hide HUD `150 ms` → capture → save `Vault/screenshots/` → copy clipboard → pop card) | Tests verify 500-item eviction respects pinned items, secret regex skipping, and clean image capture |
| `T15` | `workers/productivity/vault.py` & `ask_file.py` | **Dual File Indexer & Zero-LLM "Ask File":** Indexes `Vault/` + read-only `Downloads`/`Documents`/`Desktop` (+ optional Everything CLI); metadata, preview (image/PDF/DOCX/CSV/TXT/code), regex search inside file, TF-IDF top keywords, Undo soft-delete via `Vault/trash/` | Tests verify dual-index search, regex match highlights, TF-IDF keywords, and soft-delete restore |
| `T16` | `workers/productivity/docx_gen.py` & `autotype.py` | **Word `.docx` Generator & Safe `SendInput` Auto-Type:** `python-docx` with 4 templates (Catatan Rapat, Laporan, Surat/Umum, Tabel CSV/Clipboard); restores `prev_hwnd`, simulates char-by-char `SendInput` with adjustable speed, global `Esc` kill-switch, mandatory confirmation `>100` chars | Tests generate & validate all 4 `.docx` templates; Auto-Type confirmation gate & `Esc` abort verified |
| `T17` | `workers/vision/` | **OCR ("Baca Layar") & QR Scanner:** `Windows.Media.Ocr` (0 MB extra, ID/EN, full/window/region) + `zxing-cpp` QR/barcode scanner (multi-QR `[1][2]`, suspicious/shortener URL warning, Copy/Open/Save Vault) | Tests verify QR decoding on fixture images (including multi-QR & shortener flagging) and OCR wrapper contract |
| `T18` | `src/` Floating Cards & Sticky Holo | **Interactive Floating Deck & Detachable Sticky Cards:** Real thumbnails, `[1][2][3]` voice/keyboard/click/drag-out transfer to Explorer/WhatsApp/Browser, detachable semi-transparent Sticky Holo Tauri secondary windows, custom reminder toast UI | Live browser audit passes 7-Axis Anti-Slop Gate + `./scripts/verify.sh` 100% green |

---

## Phase 4 — Web, OAuth2, Analytics, Macro & Release (`T19`–`T24`)

> **Milestone Reached:** **Full Maximum JARVIS Zero v1.0** — Online web intelligence without AI API keys, full Google Calendar/Docs/Spotify OAuth2, YouTube `yt-dlp`, local analytics toolkit, Windows OS controls, GUI Macro Builder, drop-in plugins, and portable `.exe` release.

| Ticket | Owner Module | Detailed Deliverables | Done Criteria |
| :--- | :--- | :--- | :--- |
| `T19` | `workers/web_oauth/web_tools.py` | **Web Status Monitor, Fetch & Zero-AI Search:** HTTP status/latency/redirects/DNS/IP/SSL expiry + periodic background monitor alerts; `httpx` + `trafilatura`/`selectolax` clean text/links/tables export (MD/CSV/JSON/Word); DuckDuckGo/SearXNG/GCSE 5-card search | Tests with mocked HTTP responses verify SSL/redirect parsing, table extraction, timeout diagnostics, and 5-card search |
| `T20` | `workers/web_oauth/oauth_dpapi.py` & `google_*.py` | **Windows DPAPI Token Vault + Google Calendar & Google Docs OAuth2:** Local loopback OAuth2 sign-in, encrypted `data/oauth.vault` via Windows DPAPI, full Google Calendar CRUD (read/create/update/delete events) and Google Docs CRUD (search/read/append/create) | Unit tests verify DPAPI wrapper / mock encryption, token refresh handling, and Calendar/Docs API payloads |
| `T21` | `workers/web_oauth/spotify.py` & `youtube.py` | **Spotify Web API OAuth2 & YouTube `yt-dlp`:** Direct Spotify search & playback, volume, Now Playing Holo card; `yt-dlp` zero-API YouTube search returning `[1][2][3]` thumbnail/duration cards for browser or background audio playback | Tests verify Spotify playback command mapping and `yt-dlp` result parsing into Holo cards |
| `T22` | `workers/productivity/analytics.py` & `win_controls.py` | **Lightweight Local Analytics & Windows OS Controls:** CSV/Excel/clipboard stats (`sum/avg/min/max/count/median` + HUD mini-chart), text stats, JSON formatter/validator, 2-text diff, file hash; Start Menu app auto-index + aliases, volume/mute, brightness, lock/sleep, Wi-Fi/BT, timer/stopwatch, kill hung app | Pytest verifies all statistical/diff/JSON/hash outputs accurately; Windows control command table validated |
| `T23` | `src/` + `jarvis-core` | **GUI Macro/Routine Builder, Drop-In `skills/` & Full Telemetry:** Visual multi-step routine builder (*"mode kerja"*), `skills/*/manifest.json` plugin loader, optional Windows PDH/NVML GPU + battery/temp telemetry | Integration test runs custom 3-step macro & loads a sample drop-in skill from `skills/` |
| `T24` | `scripts/` & `src-tauri/` | **Windows 10/11 Hardware Verification & Portable `.exe`/NSIS Release:** Execute full Windows checklist in `docs/build-memory/DEFERRALS.md`, bundle portable Python runtime + Tauri release binary + NSIS installer, finalize v1.0 release notes | Clean Windows 10/11 install verified from cold boot to tray, clap wake, voice MVP, OCR/QR, OAuth2, and uninstall |

---

## Quick Dispatch Guide for Next Agent Session

To immediately start **Phase 2 (Voice MVP)** in a fresh agent session, paste:
> *"Read `AGENTS.md`, `ROADMAP.md`, `ARCHITECTURE.md`, and `docs/build-memory/BUILD_INDEX.md`. Implement Phase 2 Tickets `T7` through `T12` strictly following `WORKFLOW.md` (TDD + Anti-Slop 7-Axis Gate + `./scripts/verify.sh` + 2-Pass Self-Review)."*
