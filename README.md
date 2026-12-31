# JARVIS Zero

Asisten desktop Windows 10/11 **100% tanpa LLM dan tanpa AI API key** dengan antarmuka **Iron Man Holo HUD**, wake trigger tepuk tangan 2x (*prok-prok*) terlatih lokal, dan arsitektur modular multi-worker.

## Dokumentasi Lengkap (Agent-Ready)

Repository ini disusun agar manusia maupun coding agent lain (Antigravity, Claude Code, Codex, Cursor, Goose, Devin) dapat langsung melanjutkan pengembangan secara sistematis tanpa kehilangan konteks:

| Dokumen | Isi Utama |
| :--- | :--- |
| [`AGENTS.md`](./AGENTS.md) | Aturan wajib, hard invariants, peta repo, dan perintah kanonik untuk agent |
| [`PRD.md`](./PRD.md) | Product Requirements Document (70 keputusan terkunci, budget performa, definisi MVP vs Max) |
| [`ARCHITECTURE.md`](./ARCHITECTURE.md) | Diagram arsitektur proses, state machine, kontrak NDJSON JSON-RPC 2.0, pipeline DSP/MFCC, skema SQLite FTS5, & lifecycle `prev_hwnd` |
| [`WORKFLOW.md`](./WORKFLOW.md) | Disiplin TDD, failure-case testing, Anti-Slop 7-Axis Quality Gate, & 2-Pass Self-Review |
| [`ROADMAP.md`](./ROADMAP.md) | Peta jalan sistematis **4 Fase · 24 Tiket (`T1`–`T24`)** dari Core → Voice MVP → Daily Driver → Full Max v1.0 |
| [`docs/BLUEPRINT.md`](./docs/BLUEPRINT.md) | Master Blueprint lengkap hasil 7 ronde `/grill-me` (Q1–Q70) |
| [`docs/build-memory/`](./docs/build-memory/) | Ledger progres (`BUILD_INDEX.md`), ADR (`ARCHITECTURE_DECISIONS.md`), matriks `COVERAGE_MATRIX.csv`, & gap Windows (`DEFERRALS.md`) |

---

## Ringkasan 4 Fase Menuju Versi Maksimal

1. **Fase 1 — Core Foundation (`T1`–`T6`, Selesai):** Tauri v2 *Iron Man Holo* HUD, Rust daemon (`jarvis-core`), System Tray (Hijau/Cyan/Abu), global hotkey `Ctrl+Alt+Space`, `prev_hwnd` focus capture, Python `audio_wake` worker (NumPy DSP + 13-dim MFCC + adaptive noise floor + WASAPI loopback guard), 3-step guided Clap Training Wizard, GUI Settings (`settings.sqlite`), dan Workers & Self-Diagnostics.
2. **Fase 2 — Functional Voice MVP (`T7`–`T12`, Berikutnya):** `faster-whisper` (`base`/`small` INT8) hot-standby, `Silero VAD` ONNX jeda hening `2.0s`, parser 3-lapis tanpa LLM (`Regex` → `rapidfuzz` → `TF-IDF/LR`), slot extractor ID/EN, context stack 10 item, chained commands, top-3 disambiguation chips, dan TTS offline (Piper/SAPI).
3. **Fase 3 — Daily Driver Productivity & Vision (`T13`–`T18`):** Reminders SQLite tahan reboot, Notes Markdown + FTS5, Clipboard watcher (max 500 + skip rahasia), Screenshot (Full & Drag), Vault dual index + zero-LLM "Tanya File", floating drag-out & Sticky Holo cards, `Windows.Media.Ocr`, `zxing-cpp` QR scanner, `python-docx` 4 template, dan `SendInput` Auto-Type (`Esc` kill-switch).
4. **Fase 4 — Full Maximum v1.0 (`T19`–`T24`):** Website status/SSL monitor, `httpx`/`trafilatura` fetch, zero-AI 5-card search, Google Calendar + Google Docs + Spotify OAuth2 (token lokal terenkripsi Windows DPAPI), YouTube `yt-dlp`, toolkit analisa ringan (CSV/stats/JSON/diff/hash), kontrol OS Windows, GUI Macro Builder, drop-in `skills/` plugin, dan rilis portable `.exe` / NSIS installer.

---

## Verifikasi Lokal

```bash
./scripts/verify.sh
```

## Menjalankan Preview Live HUD (Browser + Worker Python Asli)

```bash
JARVIS_AUDIO_HEADLESS=1 .venv/bin/python scripts/dev_bridge.py
# Di terminal lain:
npm run dev
```

## Setup & Build di Windows 10/11

```powershell
.\scripts\setup-windows.ps1
.\scripts\build-windows.ps1
```

Lihat [`docs/build-memory/DEFERRALS.md`](./docs/build-memory/DEFERRALS.md) untuk daftar pemeriksaan hardware/Win32 yang perlu divalidasi langsung di Windows 10/11 (mikrofon WASAPI fisik, loopback speaker, registry auto-start, dan transparansi WebView2).
