# JARVIS Zero

Asisten desktop Windows 10/11 **100% tanpa LLM dan tanpa AI API key** dengan HUD bergaya *Iron Man Holo*, deteksi tepuk tangan 2x (*prok-prok*) terlatih lokal, dan arsitektur modular multi-worker.

## Status Saat Ini: Fase 1 Complete (Verified di Linux VM)

| Fase | Ruang Lingkup | Status |
| :--- | :--- | :--- |
| **Fase 1** | Core Tauri v2 HUD + Rust daemon + System Tray (Hijau/Cyan/Abu) + Global Hotkey (`Ctrl+Alt+Space`) + Python `audio_wake` worker (DSP + 13-dim MFCC + Adaptive Noise Floor + Loopback Guard) + Guided 3-Step Clap Training Wizard + GUI Settings (`settings.sqlite`) + Workers & Diagnostics | **Selesai (Fase 1)** |
| **Fase 2** | `faster-whisper` (`base`/`small` INT8) + Silero VAD 2.0s + 3-layer parser (`Regex` → `rapidfuzz` → `TF-IDF/LR`) + Context Stack 10 item + Chained Commands + Piper/SAPI TTS | Planned |
| **Fase 3** | Reminders SQLite + Notes Markdown FTS5 + Clipboard Watcher (500 cap) + Screenshot (Full & Drag) + Vault Dual Index + OCR (`Windows.Media.Ocr`) + QR (`zxing-cpp`) + `python-docx` 4 templates + Auto-Type (`SendInput` + `Esc` kill-switch) | Planned |
| **Fase 4** | Web monitor & `httpx`/`trafilatura` fetch + 5-card zero-AI search + Google Calendar/Docs/Spotify OAuth2 (Windows DPAPI) + YouTube `yt-dlp` + Analytics toolkit + Macro Builder + drop-in `skills/` + portable `.exe` | Planned |

## Arsitektur

- `src-tauri/` — Shell Tauri v2 (frameless, transparent, always-on-top, sembunyi ke System Tray saat standby, tangkap `prev_hwnd` sebelum mencuri fokus keyboard).
- `src-tauri/crates/jarvis-core/` — Library daemon Rust: `paths.rs`, `config.rs` (`settings.sqlite` WAL), `db.rs` (`jarvis.db` WAL + FTS5), `ipc.rs` (NDJSON JSON-RPC 2.0), `supervisor.rs` (isolasi & auto-restart worker), `telemetry.rs`, `window_win.rs`.
- `workers/audio_wake/` — Worker Python murni NumPy: `dsp.py` (1–4 kHz band ratio, 13-dim MFCC, 32-band FFT), `clap_detector.py`, `trainer.py` (3-step wizard), `audio_io.py` (default mic hot-plug + opsional WASAPI loopback), `worker.py`.
- `src/` — Frontend Vanilla TypeScript + Vanilla CSS (*Obsidian-Navy Aerospace Holo*, zero Tailwind, zero raw emojis, `tabular-nums`, 8-state interactive controls, canvas `requestAnimationFrame` auto-pause saat tersembunyi).
- `docs/build-memory/` — Ledger keputusan arsitektur (`ARCHITECTURE_DECISIONS.md`), coverage Q1–Q70 (`COVERAGE_MATRIX.csv`), progres (`BUILD_INDEX.md`), dan gap verifikasi Windows (`DEFERRALS.md`).

## Verifikasi Lokal

```bash
./scripts/verify.sh
```

## Menjalankan Preview Live HUD (Browser + Worker Python Asli)

```bash
.venv/bin/python scripts/dev_bridge.py
# Di terminal lain:
npm run dev
```

## Setup & Build di Windows 10/11

```powershell
.\scripts\setup-windows.ps1
.\scripts\build-windows.ps1
```

Lihat `docs/build-memory/DEFERRALS.md` untuk daftar pemeriksaan hardware/Win32 yang perlu divalidasi langsung di Windows 10/11 (mikrofon WASAPI fisik, loopback speaker, registry auto-start, dan WebView2 acrylic transparency).
