# JARVIS Zero (v3.0)

Asisten desktop Windows 10/11 **100% full local, tanpa LLM dan tanpa AI API key** dengan tampilan **Cyber-Vignette Luxury Full-Screen HUD + Precision Cyber-Arc Voice Core**, **zero-freeze async Tauri**, **singleton supervisor (tanpa duplikasi worker)**, **Faster-Whisper INT8 offline STT bebas deadlock**, **Super-NLU 69 intent / 2.623 contoh**, **Tasks + Live Timers + Pomodoro**, **Voidtools Everything-CLI**, dan **Routines & Automation simpel**.

## Pembaruan Besar v3.0 (Milestones V3-M1–V3-M5)
- **V3-M1 — Zero-Freeze Async Tauri & Singleton Supervisor:** Seluruh `#[tauri::command]` berjalan non-blocking (`spawn_blocking`), `dispatcher_worker.py` berbagi **1 supervisor Rust tunggal** via HTTP RPC bridge lokal (`127.0.0.1` + bearer token) sehingga **tidak ada lagi duplikasi 8 worker / 2× RAM model**, dan 4 worker sekunder (`vision`, `web_oauth`, `knowledge`, `devtools`) dimuat *lazy on-demand*.
- **V3-M2 — Faster-Whisper `medium` Bebas Deadlock:** `SharedMicCapture` kini hanya mengantre frame di callback PortAudio dan memproses di thread consumer terpisah (dengan *fallback* resampling otomatis `44.1/48 kHz → 16 kHz`). Model dimuat asinkron (`device="cpu", compute_type="int8"`) sesuai `settings.sqlite`, dengan `stt.level` real-time.
- **V3-M3 — Tasks, Live Timers, Smart Web Fallback & Everything-CLI:** CRUD `tasks` persisten, timer *ticking* live (`win.timer_tick` / `win.timer_done` + chime lembut), fallback otomatis web (`buka google`, `buka spotify di chrome`), integrasi Voidtools Everything-CLI (`es.exe` dengan `-sort date-modified-descending`) + scanner lokal cepat depth-2, dan perbaikan kebocoran konteks.
- **V3-M4 — Super-NLU Bilingual (69 Intent · 2.623 Contoh):** Generator deterministik `scripts/build_nlu_dataset.py`, `rapidfuzz`, normalizer slang/typo Whisper (`alaram`, `krome`, `pomodorro`, `mnt`, `dtk`, `skrg`), serta hybrid word (1–2) + char_wb (3–4) TF-IDF.
- **V3-M5 — Cyber-Vignette Luxury HUD & Live Strip:** Vignette gelap obsidian-cyan yang ringan (tanpa full-screen blur berat WebView2), corner micro-reticles, **Cyber-Arc Voice Core** (`DPR ≤ 1.5`), **Live HUD Strip** (Timer, Pomodoro, Tugas, status model suara), dan pembaruan angka timer tanpa *flicker*.

## Pembaruan Besar v2.0 (Milestones M1–M5)
- **M1 — Real Offline STT & NLU Semantik Lokal:** Menghapus fallback palsu `"cek status"`, mengaktifkan `faster-whisper` INT8 + `ModelManager` (unduh otomatis dengan progress bar jujur di Onboarding/Pengaturan), normalizer slang ID/EN + perbaikan fonetik Whisper, **Unified Tool Registry** (`57` intent), **self-learning** koreksi lokal (`nlu_corrections`), dan kontrol OS/aplikasi Windows nyata (fuzzy app launcher, media, window snap, volume/kecerahan relatif, jam, kalkulator, baterai, timer).
- **M2 — Multi-Cluster Clap Detector & Trainer 6 Pasang:** Dynamic Gain Normalization + `ClapProfile` v2 (menyimpan variasi `near/medium/far` + blacklist suara pengganggu `"Bukan tepukan"` + keyboard burst guard + tempo fleksibel `120–850 ms`), wizard training simpel **~25 detik** (2 detik diam + 6 variasi tepuk), ganti mikrofon cepat, dan wake word lokal opsional (*"Hey Jarvis"*).
- **M3 — Full-Screen 70% Overlay & Fluid Voice Circle:** Tampilan penuh transparan `70%` (`backdrop-filter: blur(22px)`), lingkaran suara organik di tengah layar, respon teks bergaya ketikan halus (*smooth typewriter*), serta kartu hasil besar interaktif (Folder SVG peek, Gambar/Screenshot Quick Look + OCR, Dokumen, Media, Info, drag-out, hover Copy/Pin Sticky).
- **M4 — Glass Drawer 4 Menu, Simple Routines & First-Run Onboarding:** Navigasi sekunder dirapikan ke Glass Drawer (**4 menu inti**: `Routines & Automation`, `Perpustakaan & File`, `Latih Tepukan`, `Pengaturan` dengan bagian `Advanced / Pengembang` tersembunyi), Automation dirombak jadi **Routine & Resep Simpel** (preset siap pakai, blok langkah vertikal, buat dari kalimat natural — tanpa editor JSON/DAG), dan Onboarding 1 layar.
- **M5 — Verifikasi Menyeluruh & GitHub Actions `.exe`:** Suite tes `pytest` v2 (37+ kalimat natural, multi-jarak tepuk, blacklist, routines), audit E2E Playwright Chromium (`1440×900` & `900×640`), CI Linux/Windows (`cargo test` + `cargo check`), dan auto-build installer Windows NSIS + Portable ZIP.

## Dokumentasi Lengkap (Agent-Ready)

Repository ini disusun agar manusia maupun coding agent lain (Antigravity, Claude Code, Codex, Cursor, Goose, Devin) dapat memahami seluruh arsitektur dan melanjutkan atau memelihara proyek secara deterministik:

| Dokumen | Isi Utama |
| :--- | :--- |
| [`AGENTS.md`](./AGENTS.md) | Aturan wajib, 7 hard invariants, peta repositori, dan perintah kanonik |
| [`PRD.md`](./PRD.md) | Product Requirements Document (Q1–Q70 + ekstensi Fase 5–7 Q71–Q78, budget performa, MVP vs Full) |
| [`ARCHITECTURE.md`](./ARCHITECTURE.md) | Diagram topologi 8 worker + dispatcher, state machine, kontrak NDJSON JSON-RPC 2.0, pipeline audio/STT/RAG/DAG, skema SQLite FTS5, & lifecycle `prev_hwnd` |
| [`WORKFLOW.md`](./WORKFLOW.md) | Disiplin TDD, failure-case testing, Anti-Slop 7-Axis Quality Gate, & 2-Pass Self-Review |
| [`ROADMAP.md`](./ROADMAP.md) | Peta jalan sistematis **7 Fase · 36 Tiket (`T1`–`T36`)** dari Core Foundation hingga Knowledge RAG, Automation Studio, DevTools & Skills SDK |
| [`docs/BLUEPRINT.md`](./docs/BLUEPRINT.md) | Master Blueprint lengkap hasil `/grill-me` (Q1–Q70) + Addendum Fase 5–7 (Q71–Q78) |
| [`docs/build-memory/`](./docs/build-memory/) | Ledger progres (`BUILD_INDEX.md`), ADR (`ARCHITECTURE_DECISIONS.md`), matriks `COVERAGE_MATRIX.csv`, & catatan deferrals (`DEFERRALS.md`) |

---

## Ringkasan 7 Fase Terimplementasi

1. **Fase 1 — Core Foundation (`T1`–`T6`):** Tauri v2 *Iron Man Holo* HUD, Rust daemon (`jarvis-core`), System Tray (Hijau/Cyan/Abu), global hotkey `Ctrl+Alt+Space`, `prev_hwnd` focus capture, `audio_wake` worker (NumPy DSP + 13-dim MFCC + adaptive noise floor + WASAPI loopback guard), 3-step guided Clap Training Wizard, GUI Settings (`settings.sqlite`), dan Workers & Diagnostics.
2. **Fase 2 — Functional Voice MVP (`T7`–`T12`):** `stt_parser` worker dengan Silero VAD ONNX (`2.0s` countdown ring + `0.4s` no-speech guard), offline STT (`faster-whisper` INT8 + fallback deterministik), parser 3-lapis tanpa LLM (`Regex` → fuzzy Damerau-Levenshtein/`rapidfuzz` → pure-NumPy/sklearn `TF-IDF/LR`), slot extractor ID/EN, context stack 10 item, chained commands, top-3 disambiguation chips, TTS offline (Piper/SAPI5), dan Undo log.
3. **Fase 3 — Daily Driver Productivity & Vision (`T13`–`T18`):** `productivity` & `vision` workers — Reminders SQLite UTC tahan reboot + toast Snooze/Selesai, Notes Markdown + FTS5, Clipboard watcher (max 500 + pin retention + filter rahasia), Screenshot (Full & Drag Region modal), dual Vault + zero-LLM "Tanya File", `python-docx` 4 template, `SendInput` Auto-Type (`Esc` kill-switch, wajib konfirmasi `>100` karakter), `Windows.Media.Ocr`, `cv2`/`zxing-cpp` QR scanner + link warning, serta Sticky Holo detached cards.
4. **Fase 4 — Web, OAuth2, Analytics & OS Controls (`T19`–`T24`):** `web_oauth` + `productivity` P4 — HTTP/DNS/SSL website monitor, `httpx` + `trafilatura`/`beautifulsoup4` fetch/export, zero-AI 5-card search, Google Calendar + Google Docs + Spotify OAuth2 (token lokal terenkripsi Windows DPAPI di `oauth.vault`), YouTube search, toolkit analisa ringan (CSV/XLSX/stats/JSON/diff/hash), kontrol OS Windows (`pycaw`/Start Menu/brightness/lock/timer/kill), dan Macro Builder.
5. **Fase 5 — Local Knowledge Graph & Hybrid Semantic RAG (`T25`–`T28`):** `knowledge` worker — semantic chunking, pencarian hibrida BM25 (`knowledge_fts`) + vektor SVD NumPy (`knowledge_vectors`) via Reciprocal Rank Fusion, extractive QA dengan sitasi `[1][2]`, graph `[[wiki-links]]` & `#tags`, detektor duplikat (SHA-256 & Jaccard), dan tab **Knowledge** di HUD.
6. **Fase 6 — Proactive Automation Studio, Focus Shield & DAG Flows (`T29`–`T32`):** `automation` worker — aturan pemicu proaktif (`active_window`, `cpu_gt`, `ram_gt`, `battery_lt`, `idle_s`, `clipboard_regex`), Pomodoro & Focus Shield, workspace snapshot capture/restore, engine DAG workflow bercabang dengan interpolasi variabel & deteksi siklus, serta tab **Automation** di HUD.
7. **Fase 7 — Speaker Verification, DevTools & Sandboxed Skills SDK (`T33`–`T36`):** Verifikasi suara MFCC (`speaker_id.py`) + gestur aditif `triple_clap`/`snap_pair`, `devtools` worker (Git status/log/diff, listening ports, proses, log tailer, script runner aman), Plugin SDK berbasis izin (`workers/common/plugin_sdk.py`) + skill bawaan `skills/quick_calc` & `skills/password_gen`, tab **Dev & Skills** di HUD, dan audit E2E Playwright (`scripts/audit_hud_e2e.py`).

---

## Verifikasi Lokal

### Windows (PowerShell)
```powershell
.\scripts\verify-windows.ps1
python scripts/audit_hud_e2e.py
```

### Linux / CI / Git Bash
```bash
./scripts/verify.sh
```

## Menjalankan Preview Live HUD (Browser + Semua Worker Python Asli)

```powershell
# PowerShell:
$env:JARVIS_AUDIO_HEADLESS="1"; python scripts/dev_bridge.py
# Di terminal lain:
npm run dev
```

```bash
# Linux/bash:
JARVIS_AUDIO_HEADLESS=1 .venv/bin/python scripts/dev_bridge.py
npm run dev
```

## Setup & Build Desktop Tauri di Windows 10/11

### Opsi 1 — Unduh Prebuilt Installer `.exe` dari GitHub Actions (Tanpa Install Rust)
Workflow [`.github/workflows/build-windows.yml`](./.github/workflows/build-windows.yml) otomatis mem-build **installer NSIS (`.exe`)** dan **arsip Portable ZIP** pada runner `windows-latest` setiap kali push ke `main`, tag `v*`, atau dijalankan manual (`workflow_dispatch`):
1. Buka tab **Actions** di repositori GitHub → pilih workflow **Build Windows Desktop (Tauri v2 NSIS)**.
2. Pilih run terbaru yang berstatus hijau → bagian **Artifacts** → unduh **`JARVIS-Zero-Windows-x64-Release`**.
3. Ekstrak lalu jalankan installer NSIS `.exe` (atau gunakan `JARVIS-Zero-Windows-x64-Portable.zip`). Pastikan Python 3.12+ dan dependensi `workers/requirements-windows.txt` terpasang di sistem Anda.

### Opsi 2 — Build Lokal (Memerlukan Rustup + MSVC Build Tools)
```powershell
.\scripts\setup-windows.ps1
.\scripts\build-windows.ps1
```

> **Catatan Host Tanpa Rust:** Jika `cargo`/`rustc` belum terpasang di mesin Windows, `.\scripts\verify-windows.ps1` tetap menjalankan audit zero-`print()`, 103 tes `pytest`, `tsc`, `vitest`, `vite build`, dan memberi peringatan untuk langkah Rust `cargo test` / `cargo check`. Lihat [`docs/build-memory/DEFERRALS.md`](./docs/build-memory/DEFERRALS.md) untuk daftar lengkap pemeriksaan Rust & hardware Windows 10/11.
