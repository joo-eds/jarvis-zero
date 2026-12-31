# PRD.md — Product Requirements Document (JARVIS Zero)

> **Version:** 2.0 (Locked 70-decision `/grill-me` specification Q1–Q70 + Phases 5–7 Extensions Q71–Q78)  
> **Target Platform:** Windows 10 / Windows 11 (x64, multi-monitor, DPI-aware)  
> **Core Constraint:** 100% Zero LLM & Zero AI API Key

---

## 1. Product Vision & Problem Statement

Power users on Windows want a *Jarvis-class* voice-triggered desktop assistant that feels instantaneous, futuristic, and agentic — opening apps, checking websites, taking notes/reminders, inspecting clipboard, capturing screenshots, reading screens (OCR), scanning QR codes, creating Word files, auto-typing, indexing a local Second Brain with citations, running focus/DAG desktop automations, inspecting Git/ports, and controlling Google Calendar/Docs/Spotify/YouTube — **without paying for LLM API keys, suffering cloud latency, or risking AI hallucinations**.

**JARVIS Zero** solves this with a deterministic, offline-first architecture:
- **Wake by Sound:** Double-clap (*"prok prok"*) plus optional `triple_clap` / `snap_pair` gestures and acoustic speaker verification, backed by `Ctrl+Alt+Space` and System Tray.
- **Hands-Free Stay-Open Loop:** HUD appears on the cursor's monitor, listens, auto-executes after `2.0s` of silence, and stays open for follow-up commands until dismissed (`"tutup"`, `"tidur"`, `"selesai"`, `"diam"`, or close).
- **Iron Man Holo Command Deck:** Translucent obsidian-navy chamfered 7-tab HUD with reactive 60fps Arc Ring FFT, interactive draggable/pinnable floating cards `[1][2][3]`, Sticky Holo widgets, live telemetry, and zero AI-slop visual clutter.

---

## 2. Target User & Daily Usage Profile

- **Primary User:** Indonesian/English bilingual Windows laptop developer & knowledge worker who frequently mixes Indonesian and English commands (e.g., *"buat catatan rapat terus ingatkan 20 menit lagi"*, *"tanya vault tentang arsitektur"*, *"mulai fokus pomodoro"*).
- **Operating Environment:** Quiet bedroom, normal workspace, or louder environments (handled via continuous adaptive noise floor + WASAPI speaker loopback suppression + `Ctrl+Alt+Space` fallback).

---

## 3. Non-Functional Requirements (Hard Budgets)

| Metric | Requirement | Ref |
| :--- | :--- | :--- |
| **LLM / AI API Dependency** | Strictly `0` — zero LLM weights, zero AI API keys | Core |
| **Hot-Standby RAM Budget** | `200–400 MB` RAM budget via lazy library imports & on-demand low-frequency workers | Q2, Q21 |
| **Command Parsing Latency** | `<5 ms` (Regex → fuzzy match → local TF-IDF/LR) | Q31 |
| **Clap Trigger Latency** | `<150 ms` after second clap decay; window `150–650 ms`; cooldown `1500 ms` | Q11, Q13 |
| **Silence Auto-Execute** | `2.0s` default (configurable `1.0s–4.0s`) via Silero VAD ONNX (+ RMS/ZCR fallback) | Q23, Q24 |
| **Fault Isolation** | Crash in any Python worker MUST NOT crash the Rust core daemon or HUD; bounded auto-restart | Q3 |
| **Data Locality & Security** | 100% local laptop storage; no cloud sync; OAuth2 tokens encrypted via Windows DPAPI; URL/script/permission sandboxing | Q7, Q10, Q64–Q66, Q78 |
| **Safety Guardrails** | Tiered safety: safe actions instant; medium risk 3s countdown confirm; destructive, `dev.run_script`, & auto-type `>100` chars explicit `Ya / Batal` | Q9, Q38 |
| **UI Frame & GPU Efficiency** | 60fps Arc Ring FFT when visible; `0%` animation loop when hidden in System Tray | Q42, Q47 |

---

## 4. Functional Requirements by Domain

### 4.1 Wake Trigger, Audio, Offline Voice & Speaker ID (Q11–Q30, Q76)
- **Hybrid Clap Detector & Multi-Gestures:** Transient spike + `1–4 kHz` spectral band ratio + 13-dim MFCC cosine match against `config/clap_profile.json` + continuous adaptive noise floor + WASAPI loopback speaker suppression; additive `triple_clap` (`<= 900 ms`) and `snap_pair` (`2–6 kHz`) gesture slots.
- **Speaker Verification (Q76):** Optional 13-dim MFCC + delta-MFCC cosine voiceprint enrollment & verification (`speaker_profiles` / `speaker_profile.json`) rejecting impostor speakers.
- **Guided 3-Step GUI Training Wizard:** (1) 3s room noise calibration → (2) `8×` double-clap capture with live rejection feedback → (3) live match score test bench & save.
- **Hot-Plug Mic & Re-Trigger:** Follows Windows Default Mic safely; double-clapping while HUD is open interrupts TTS and restarts listening.
- **Offline STT (Phase 2):** `faster-whisper` (`base`/`small` INT8) with deterministic acoustic/fixture fallback + `Silero VAD` ONNX `2.0s` visual countdown ring (`Enter` flush, `Esc` abort) + rolling interim preview + `0.4s` no-speech filter + Piper/SAPI5 offline TTS & sci-fi SFX.

### 4.2 Zero-LLM Brain & Agentic Workflow (Q31–Q40)
- **3-Layer Parser:** Exact Regex/Rules → fuzzy match (`rapidfuzz` / Damerau-Levenshtein + token-sort) → TF-IDF + Softmax Logistic Regression (`sklearn` / pure-NumPy, `<1 ms`).
- **Natural ID/EN Slot Extractor:** Dates/times (*"besok jam 3 sore"*, *"20 menit lagi"*), URLs, file paths, app aliases, ordinal selectors (*"nomor dua"*), `#tags`, free text payload, plus multi-turn missing slot prompts.
- **Short-Term Context Stack & Chained Commands:** 10-item FIFO context stack (`"ini"`, `"itu"`, `"yang tadi"`, `"barusan"`); splits `"terus"`, `"lalu"`, `"kemudian"`, `"sama"`, `"dan"` while preserving quotes/URLs.
- **Disambiguation, Undo & Diagnostics:** Top-3 suggestion chips (click or say `"satu"/"dua"/"tiga"`); searchable `action_log` + `"batalin tadi"` / 1-click Undo (`undone` guard against double-undo); human-readable error toasts with *Coba Lagi*, *Settings*, *Copy Error*.

### 4.3 Iron Man Holo UI & 7-Tab Navigation (Q41–Q50)
- **Standby:** 100% hidden in System Tray (Green = Standby, Cyan = Listening, Gray = Muted).
- **7-Tab Active HUD:** `Command Deck`, `Knowledge`, `Automation`, `Dev & Skills`, `Clap Trainer`, `Workers & Log`, `Settings` — frameless transparent chamfered deck centered on the cursor's monitor (DPI-aware), stealing keyboard focus while saving `prev_hwnd`.
- **Interactive Floating Cards & Sticky Holo:** Numbered `[1][2][3]`, drag-out, quick actions, detached semi-transparent `sticky-*` desktop widgets, `regionSelector.ts` capture modal, and custom Reminder Toasts (`Snooze 5m/15m/1j`, `Selesai`, `Buka`).

### 4.4 Productivity & Vision Suite (Q51–Q60)
- **Reminders:** Persistent UTC ISO-8601 SQLite daemon surviving reboot/sleep, recurring rules, missed-reminder boot alerts.
- **Notes:** Real Markdown files in `Vault/notes/` + FTS5 + auto-title/timestamp/`#tag` + append & trash undo.
- **Clipboard Watcher:** Real-time history capped at 500 items, SHA-256 dedupe, pin protection on eviction, automatic skip of secrets/password managers.
- **Screenshots:** Full Screen & Drag Region modes with `150 ms` HUD auto-hide, saved to `Vault/screenshots/` + clipboard + card.
- **Vault, "Ask File" & `.docx`:** Dual index (`Vault/` + read-only `Downloads`/`Documents`/`Desktop` + optional Everything CLI); zero-LLM preview/regex/TF-IDF keywords; `python-docx` 4 templates (`rapat`, `laporan`, `surat`, `tabel`).
- **Auto-Type, OCR & QR:** `prev_hwnd`-restoring `SendInput` (`VK_RETURN` + `KEYEVENTF_UNICODE`, `Esc` kill-switch, confirm `>100` chars); `Windows.Media.Ocr`; `zxing-cpp` / `cv2` multi-QR scanner with suspicious-URL warning + QR generator.

### 4.5 Web, OAuth2, Analytics & Windows OS (Q61–Q69)
- **Web Tools & Search:** HTTP/DNS/latency/SSL expiry + `web_monitors` alerts (`5 MB` body cap, `5`-redirect bound); `httpx` + `trafilatura`/`beautifulsoup4` export; zero-AI DuckDuckGo/SearXNG/GCSE 5-card search.
- **OAuth2 (Windows DPAPI `oauth.vault`) & YouTube:** Google Calendar CRUD, Google Docs CRUD, Spotify Web API CRUD/playback, YouTube `yt_dlp`/HTML 3–5 card search.
- **Analytics & OS Controls:** CSV/XLSX stats + mini-chart, text stats, JSON formatter, unified diff, SHA-256/MD5 hash; Start Menu app index + aliases, `pycaw` volume/mute, brightness, lock/sleep, Wi-Fi/BT, timer/stopwatch, kill hung app, multi-step macro builder.

### 4.6 Cognitive Knowledge, Automation Studio, DevTools & Sandboxed Skills (Q71–Q78)
- **Q71 Hybrid RAG (`knowledge`):** Semantic overlapping chunking + BM25 (`knowledge_fts`) + pure-NumPy truncated SVD vectors (`knowledge_vectors`) merged via RRF.
- **Q72 Extractive QA & Citations:** Deterministic sentence-scoring answers with `[1][2]` clickable citations (`file_path`, line/chunk ref, snippet).
- **Q73 Knowledge Graph & Dedupe:** `[[wiki-links]]`, `#tags`, shared-entity graph + backlinks + `watchdog` / SHA-256 & MinHash Jaccard `>= 0.85` duplicate detector.
- **Q74 Proactive Triggers & Focus Studio (`automation`):** `automation_rules` (`active_window`, `cpu_gt`, `ram_gt`, `battery_lt`, `idle_s`, `schedule_cron`, `clipboard_regex`) + Pomodoro Focus Shield + live workspace snapshots.
- **Q75 DAG Workflow Engine:** Conditional branching, `{{prev.*}}`/`{{vars.*}}` variable interpolation, topological cycle validation, bounded `workflow_runs` traces.
- **Q76 Acoustic Speaker ID & Additive Multi-Gestures:** Voiceprint enrollment/verification (`audio_wake/speaker_id.py`) + `triple_clap`/`snap_pair` (`gestures.py`).
- **Q77 Local Developer Command Center (`devtools`):** Safe `shell=False` Git status/log/diff/branch, listening ports, top processes, log tailer, confirmation-gated script runner.
- **Q78 Capability-Sandboxed Skills SDK (`plugin_sdk.py` & `skills/`):** `manifest.json` permission allowlist (`fs.vault_read`, `fs.vault_write`, `net.http`, `os.clipboard_read`, `os.notify`), SQLite `skill_registry`, bundled `quick_calc` & `password_gen`.

---

## 5. Milestone Progression (Phases 1–7)

| Milestone | Phases Included | Capability Achieved | Current Status |
| :--- | :--- | :--- | :--- |
| **Core Foundation** | **Phase 1 (`T1`–`T6`)** | Tauri HUD shell, System Tray, `Ctrl+Alt+Space`, `prev_hwnd` capture, MFCC clap wake + 3-step trainer, GUI Settings | **Complete** |
| **Functional Voice MVP** | **Phase 2 (`T7`–`T12`)** | Silero VAD 2s countdown, offline STT, 3-layer zero-LLM parser, ID/EN slots, 10-item context, chained commands, offline TTS, Undo | **Complete** |
| **Daily Driver Pro** | **Phase 3 (`T13`–`T18`)** | Notes, Reminders, Clipboard 500-cap, Screenshots, Dual Vault, Ask File, `.docx` 4 templates, Auto-Type (`Esc`), OCR, QR, Sticky Holo | **Complete** |
| **Full Web & OS Suite** | **Phase 4 (`T19`–`T24`)** | Web status/fetch/search, DPAPI GCal/GDocs/Spotify OAuth2, YouTube, Analytics, Windows OS controls, Macro Builder | **Complete (Rust/Hardware Deferred)** |
| **Cognitive & Automation Suite** | **Phases 5–7 (`T25`–`T36`)** | Hybrid BM25+SVD RAG & Knowledge Graph, Focus/Workspaces/DAG Automation, Speaker ID + Triple-Clap, DevTools, Sandboxed `skills/` SDK, 77-check E2E Audit | **Complete** |
