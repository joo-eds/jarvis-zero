# PRD.md — Product Requirements Document (JARVIS Zero)

> **Version:** 1.0 (Locked from 70-decision `/grill-me` specification — see `docs/BLUEPRINT.md`)  
> **Target Platform:** Windows 10 / Windows 11 (x64, multi-monitor, DPI-aware)  
> **Core Constraint:** 100% Zero LLM & Zero AI API Key

---

## 1. Product Vision & Problem Statement

Power users on Windows want a *Jarvis-class* voice-triggered desktop assistant that feels instantaneous, futuristic, and agentic — opening apps, checking websites, taking notes/reminders, inspecting clipboard, capturing screenshots, reading screens (OCR), scanning QR codes, creating Word files, auto-typing, and controlling Google Calendar/Docs/Spotify/YouTube — **without paying for LLM API keys, suffering cloud latency, or risking AI hallucinations**.

**JARVIS Zero** solves this with a deterministic, offline-first architecture:
- **Wake by Sound:** Double-clap (*"prok prok"*) calibrated to the user's hands and room acoustics, backed by `Ctrl+Alt+Space` and System Tray.
- **Hands-Free Stay-Open Loop:** HUD appears on the cursor's monitor, listens, auto-executes after `2.0s` of silence, and stays open for follow-up commands until dismissed (`"tutup"`, `"tidur"`, `"selesai"`, `"diam"`, or close).
- **Iron Man Holo Command Deck:** Translucent obsidian-navy chamfered HUD with reactive 60fps Arc Ring FFT, interactive draggable/pinnable floating cards `[1][2][3]`, live telemetry, and zero AI-slop visual clutter.

---

## 2. Target User & Daily Usage Profile

- **Primary User:** Indonesian/English bilingual Windows laptop developer & knowledge worker who frequently mixes Indonesian and English commands (e.g., *"screenshot terus simpan ke vault"*, *"buka youtube setel lagu..."*, *"cek status web..."*).
- **Operating Environment:** Quiet bedroom, normal workspace, or louder environments (handled via continuous adaptive noise floor + WASAPI speaker loopback suppression + `Ctrl+Alt+Space` fallback).

---

## 3. Non-Functional Requirements (Hard Budgets)

| Metric | Requirement | Ref |
| :--- | :--- | :--- |
| **LLM / AI API Dependency** | Strictly `0` — zero LLM weights, zero AI API keys | Core |
| **Hot-Standby RAM Budget** | `200–400 MB` RAM allowed so Faster-Whisper `base` INT8 responds in `<1s` with zero cold start | Q2, Q21 |
| **Command Parsing Latency** | `<5 ms` (Regex → `rapidfuzz` → local TF-IDF/LR) | Q31 |
| **Clap Trigger Latency** | `<150 ms` after second clap decay; window `150–650 ms`; cooldown `1500 ms` | Q11, Q13 |
| **Silence Auto-Execute** | `2.0s` default (configurable `1.0s–4.0s`) via Silero VAD ONNX | Q23, Q24 |
| **Fault Isolation** | Crash in any Python skill worker MUST NOT crash the Rust core daemon or HUD; bounded auto-restart | Q3 |
| **Data Locality & Security** | 100% local laptop storage; no cloud sync; OAuth2 tokens encrypted via Windows DPAPI | Q7, Q10, Q64–Q66 |
| **Safety Guardrails** | Tiered safety: safe actions instant; medium risk 3s countdown confirm; destructive & auto-type `>100` chars explicit `Ya / Batal` | Q9, Q38 |
| **UI Frame & GPU Efficiency** | 60fps Arc Ring FFT when visible; `0%` animation loop when hidden in System Tray | Q42, Q47 |

---

## 4. Functional Requirements by Domain

### 4.1 Wake Trigger, Audio & Offline Voice (Q11–Q30)
- **Hybrid Clap Detector:** Transient spike + `1–4 kHz` spectral band ratio + 13-dim MFCC cosine match against `config/clap_profile.json` + continuous adaptive noise floor + WASAPI loopback speaker suppression.
- **Guided 3-Step GUI Training Wizard:** (1) 3s room noise calibration → (2) `8×` double-clap capture with live rejection feedback → (3) live match score test bench & save.
- **Hot-Plug Mic Safety:** Automatically follows Windows Default Microphone without crashing when TWS/headset connects or disconnects.
- **Re-Trigger While Open:** Double-clapping while HUD is already open interrupts TTS/output and starts a fresh listening cycle.
- **Offline STT (Phase 2):** `faster-whisper` (`base` INT8 default, `small` toggle in Settings) warm in RAM + `Silero VAD` ONNX `2.0s` visual countdown ring (`Enter` send now, `Esc` cancel) + rolling interim transcript preview + no-speech filter (`>= 0.4s`).
- **Audio Feedback (Phase 2):** Subtle sci-fi SFX chimes + offline TTS (`Piper` / Windows SAPI fallback), toggleable Mute.
- **Hybrid Input:** Voice AND direct keyboard typing always available inside the HUD.

### 4.2 Zero-LLM Brain & Agentic Workflow (Q31–Q40)
- **3-Layer Parser (Phase 2):** Exact Regex/Rules → `rapidfuzz` fuzzy match → local `scikit-learn` TF-IDF + Logistic Regression (`<1 ms`).
- **Natural ID/EN Slot Extractor:** Dates/times (*"besok jam 3 sore"*, *"20 menit lagi"*), URLs, file paths, app aliases, ordinal selectors (*"nomor dua"*), free text payload.
- **Short-Term Context Stack:** Last 10 outputs/objects supporting *"ini"*, *"itu"*, *"yang tadi"*, *"simpen screenshot barusan"*.
- **Chained Commands:** Split by `"terus"`, `"lalu"`, `"kemudian"`, `"sama"`, `"dan"` into sequential step queue displayed in HUD.
- **Disambiguation & Multi-Turn Slot Filling:** Top-3 floating suggestion chips (click or say `"satu"/"dua"/"tiga"`); asks for missing required slots (e.g., reminder time).
- **Undo & Diagnostics:** Searchable `action_log` + `"batalin tadi"` / 1-click Undo for reversible actions; human-readable error toasts with *Coba Lagi*, *Settings*, and *Copy Error*.
- **Extensibility:** Drop-in `skills/` folder with `manifest.json` + GUI Macro / Routine Builder (e.g., *"mode kerja"*).

### 4.3 Iron Man Holo UI & Floating Cards (Q41–Q50)
- **Standby:** 100% hidden in System Tray (Green = Standby, Cyan = Listening, Gray = Muted).
- **Active Command Deck:** Frameless transparent chamfered HUD centered on the cursor's monitor (DPI-aware), always-on-top, taking keyboard focus on summon (while saving `prev_hwnd`).
- **Live Telemetry Strip:** CPU%, RAM, Jarvis RAM MB, GPU% (`N/A` if absent), Temp/Battery, Net Up/Down KB/s, active workers indicator, clock, mute/close controls.
- **Interactive Floating Cards:** Numbered `[1][2][3]`, drag-and-drop out to Explorer/WhatsApp/Browser, quick actions (`Buka`, `Copy Path`, `Pin`, etc.), and **Pin / Sticky Holo** detached desktop widgets.
- **Custom Jarvis Toasts:** Reminder toasts with *Snooze 5m/15m/1j*, *Selesai*, and *Buka File/Link*.

### 4.4 Productivity & Vision Suite (Q51–Q60 — Phase 3)
- **Reminders:** Persistent SQLite daemon surviving reboot/sleep, recurring schedules, missed-reminder catch-up on boot.
- **Notes:** Real Markdown files in `Vault/notes/` indexed via SQLite FTS5, auto-title, timestamp, `#tag`, fast append.
- **Clipboard Watcher:** Real-time history capped at 500 items, hash deduplication, pin protection, automatic skip of sensitive password/key content.
- **Screenshots:** 2 focused modes — **Full Screen** and **Drag Region** — hiding HUD briefly before capture, auto-saving to `Vault/screenshots/`, copying to clipboard, and popping a floating preview card.
- **Vault & Dual File Search:** Managed `Vault/` + read-only indexed user folders (`Downloads`, `Documents`, `Desktop`) + optional Everything CLI hook.
- **Zero-LLM "Ask File":** Metadata, preview (image/PDF/DOCX/CSV/TXT/code), regex search inside file, top TF-IDF keywords, export/send actions.
- **Word `.docx` Generator:** `python-docx` with 4 templates (Catatan Rapat, Laporan, Surat/Umum, Tabel dari CSV/Clipboard).
- **Auto-Type (`"ngetik"`):** Restores `prev_hwnd`, simulates natural character-by-character `SendInput` with configurable speed, global `Esc` emergency kill-switch, mandatory confirmation over 100 chars.
- **OCR & QR:** Built-in `Windows.Media.Ocr` (0 MB extra, ID/EN) + `zxing-cpp` QR/barcode scanner with suspicious-URL/shortener warning.

### 4.5 Web, OAuth2 Integrations, Analytics & Windows OS (Q61–Q69 — Phase 4)
- **Website Status & Monitor:** HTTP status, latency (ms), redirect chain, DNS/IP, SSL expiry + periodic background alert monitor.
- **Fetch & Extract:** `httpx` + `trafilatura`/`selectolax` clean text/links/HTML tables → Markdown/CSV/JSON/Word.
- **Zero-AI Search ("Baca Google"):** DuckDuckGo/SearXNG/HTML parser or optional Google Custom Search API → 5 clean result cards with Open/Fetch/Read.
- **Full OAuth2 (Non-AI, DPAPI Encrypted):** Google Calendar (CRUD events), Google Docs (search/read/append/create), Spotify Web API (search, direct play, volume, Now Playing).
- **YouTube (`yt-dlp`):** Zero API key search → thumbnail/duration cards `[1][2][3]` to play in browser or lightweight background audio.
- **Lightweight Local Analytics:** CSV/Excel/clipboard stats (`sum/avg/min/max/count/median` + HUD mini-chart), text stats, JSON validator/formatter, 2-text diff, file hash/size.
- **Windows OS Controls:** Start Menu app auto-index + custom aliases, volume/mute, brightness, lock/sleep, Wi-Fi/Bluetooth toggle, timer/stopwatch, kill hung app, battery/network status.

---

## 5. Milestone Definition: MVP vs. Full Max Version

| Milestone | Phases Included | User Capability Achieved |
| :--- | :--- | :--- |
| **Core Foundation (Done)** | **Phase 1** | Boot to tray, calibrate *prok-prok* via 3-step wizard, summon Iron Man Holo HUD via clap or `Ctrl+Alt+Space`, live telemetry, isolated worker auto-restart, GUI Settings persisted in SQLite. |
| **Functional Voice MVP** | **Phase 1 + Phase 2** | True hands-free Jarvis loop: clap 2x → speak natural ID/EN → `2.0s` silence countdown → offline Faster-Whisper transcription → 3-layer zero-LLM intent execution + chained commands + context memory + offline TTS + `"tutup"` dismiss. |
| **Daily Driver Pro** | **Phase 1–3** | Full offline productivity powerhouse: Notes, Reminders, Clipboard 500-cap, Screenshots, Vault search, Floating drag-out & Sticky Holo cards, OCR screen reader, QR scanner, Word `.docx` generator, and safe `SendInput` Auto-Type. |
| **Full Maximum Version (v1.0)** | **Phase 1–4** | Complete agentic Windows OS suite: Web status/fetch/search, full Google Calendar + Google Docs + Spotify OAuth2 (DPAPI), YouTube `yt-dlp`, CSV/JSON/Diff analytics, full Windows system controls, GUI Macro Builder, drop-in `skills/` plugins, and portable `.exe` / NSIS installer. |
