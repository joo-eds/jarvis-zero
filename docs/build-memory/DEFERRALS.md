# Deferrals & Environment Gaps — JARVIS Zero

> Strictly separates what IS verified on this Linux dev VM from what MUST be verified on Windows 10/11 hardware or built in Phases 2–4 (`Agent--deep-research-Workflow-Skills` grounding rule).

## 1. Windows 10/11 Hardware & OS Checks Deferred From Linux VM

| Item | Reason Deferred | Code Path Ready? | Verification Required on Windows |
| :--- | :--- | :--- | :--- |
| Real WASAPI Microphone Capture & Hot-Plug (`sounddevice`) | Linux VM has no physical microphone or TWS headset | Yes (`workers/audio_wake/audio_io.py`) | Plug/unplug headset while daemon runs; verify live FFT and double-clap trigger |
| WASAPI Speaker Loopback Suppression (`pyaudiowpatch`) | Windows-only audio API | Yes (`workers/audio_wake/audio_io.py` with graceful fallback) | Play loud music from laptop speakers and confirm double-clap detector suppresses false triggers |
| Win32 `GetForegroundWindow` / `SetForegroundWindow` (`prev_hwnd`) | Windows-only user32 API | Yes (`src-tauri/crates/jarvis-core/src/window_win.rs` `#[cfg(target_os = "windows")]`) | Summon HUD via `Ctrl+Alt+Space` and clap from Notepad/Chrome; confirm `prev_hwnd` stored accurately |
| Cursor-Monitor Placement & Multi-DPI Work Area | Windows-only GDI/user32 API | Yes (`src-tauri/crates/jarvis-core/src/window_win.rs`) | Move mouse across primary/secondary monitors with 100%/150% DPI scaling |
| Windows Registry Auto-Start (`HKCU\...\Run`) | Windows-only registry API | Yes (`src-tauri/crates/jarvis-core/src/window_win.rs`) | Toggle auto-start in Settings GUI and verify registry key |
| WebView2 Transparent Acrylic Frameless Overlay & Fullscreen Overlays | Linux uses WebKitGTK; Windows uses WebView2 | Yes (`src-tauri/tauri.conf.json`) | Verify chamfered transparency, always-on-top over borderless games/slides, and tray green/cyan/gray icons |
| Windows `.exe` / Portable Folder & NSIS Installer Build | Cross-compilation to MSVC/WebView2 requires Windows host | Yes (`scripts/setup-windows.ps1`, `scripts/build-windows.ps1`) | Run `scripts/build-windows.ps1` on Windows 10/11 |
| GPU Utilization Telemetry (NVML / Windows PDH) | VM has no discrete NVIDIA GPU / PDH | Telemetry returns `gpu_percent: null` honestly (`N/A` in UI) | Integrate optional PDH/NVML collector in Phase 4 |

## 2. Roadmap Scope Intentionally Deferred to Phases 2–4

- **Phase 2 (`stt_parser` worker):** `faster-whisper` (`base`/`small` INT8), Silero VAD ONNX 2.0s countdown, rolling interim transcript, Piper/SAPI TTS, 3-layer parser (`Regex` → `rapidfuzz` → `TF-IDF/LR`), natural ID/EN slot extraction, 10-item context stack, chained commands, multi-turn slot filling, top-3 disambiguation chips, undo executor.
- **Phase 3 (`productivity` & `vision` workers):** Persistent reminders scheduler, Markdown Notes + auto-`#tag`, real-time clipboard watcher (500 cap, sensitive skip), Full & Drag Region screenshot capture, Vault dual indexer (+ optional Everything CLI), zero-LLM "Ask File", `python-docx` 4 templates, `SendInput` char-by-char auto-type with `Esc` kill-switch, `Windows.Media.Ocr`, `zxing-cpp` QR scanner.
- **Phase 4 (`web_oauth` worker & packaging):** HTTP/DNS/SSL website monitor, `httpx`/`trafilatura` extraction, zero-AI search (5 cards), Google Calendar OAuth2, Google Docs OAuth2, Spotify Web API OAuth2 (all DPAPI encrypted in `oauth.vault`), YouTube `yt-dlp`, CSV/text/JSON/diff/hash analytics toolkit, Windows OS controls, GUI Macro Builder, drop-in `skills/` plugin loader, portable `.exe` build.
