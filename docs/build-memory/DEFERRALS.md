# Deferrals & Environment Gaps — JARVIS Zero

> Strictly separates what **IS verified** on the current Windows host (Python `3.14.3` + Node `v24.15.0` + Playwright Chromium) from what **MUST be verified** on a Rust-equipped Windows 10/11 desktop host (`Agent--deep-research-Workflow-Skills` grounding rule).

---

## 1. Host Toolchain Gap: `cargo` / `rustc` Not Installed on This Windows Machine

- **Observed Environment (`win32`):** `python 3.14.3`, `pytest 9.1.1`, `node v24.15.0`, `npm`, `vitest 2.1.9`, `vite 6.4.6`, `tsc 5.6.3`, and Playwright Chromium are installed and verified passing.
- **Missing Toolchain:** `cargo` and `rustc` are **NOT installed** on `PATH` on this host. Consequently, `.\scripts\verify-windows.ps1` runs Steps `[1/7]`–`[5/7]` strictly (`exit 1` on any failure) and skips Steps `[6/7]` (`cargo test -p jarvis-core`) and `[7/7]` (`cargo check`) with an explicit warning.
- **Rust Files Structurally Reviewed (Deferred for Compilation & Execution):**
  - `src-tauri/crates/jarvis-core/src/paths.rs` (`oauth_vault` field + `ensure_dirs`)
  - `src-tauri/crates/jarvis-core/src/config.rs` (Phase 5–7 `JarvisSettings` fields + clamping + `#[serde(default)]`)
  - `src-tauri/crates/jarvis-core/src/db.rs` (`file_au` FTS5 update trigger, `PRAGMA busy_timeout=5000`, Phases 1–7 DDL parity)
  - `src-tauri/crates/jarvis-core/src/supervisor.rs` (9-slot worker registry: 8 domain workers + `dispatcher`)
  - `src-tauri/src/main.rs` & `src-tauri/src/commands.rs` (9-slot startup, `send_worker_rpc`, `execute_command` / `execute_phase1_command` alias, `prev_hwnd` focus capture & restoration, `150 ms` screenshot HUD hide/show, `undo_last_action`, `resolve_disambiguation`, `fill_command_slot`, `open_sticky_card`)
  - `src-tauri/capabilities/default.json` (`"windows": ["main", "sticky-*"]` + `"core:window:allow-close"`)
- **Required Action on Rust-Equipped Windows Host / CI (`.github/workflows/ci.yml`):**
  1. Install Rustup (`x86_64-pc-windows-msvc`) + Visual Studio C++ Build Tools + WebView2 runtime.
  2. Run `cargo test --manifest-path src-tauri\Cargo.toml -p jarvis-core -- --nocapture` (7 unit + live supervisor tests).
  3. Run `cargo check --manifest-path src-tauri\Cargo.toml` (0 warnings, 0 errors).
  4. Run `.\scripts\build-windows.ps1` to produce the Windows `.exe` and NSIS installer (`bundle\nsis\`).

---

## 2. Physical Windows 10/11 Hardware, Win32 & Live OAuth2 Checks

All worker pipelines and HUD interactions have been verified deterministically offline (`103/103` pytest, `13/13` Vitest, `77/77` Playwright E2E). The following physical OS/hardware/live-credential integrations require manual verification on a physical Windows 10/11 workstation:

| Item | Reason Deferred / Offline-Mocked | Code Path Ready? | Verification Required on Physical Windows 10/11 |
| :--- | :--- | :--- | :--- |
| Real WASAPI Microphone Capture & Hot-Plug (`sounddevice`) | Automated tests use `JARVIS_AUDIO_HEADLESS=1` and synthetic/WAV fixtures | Yes (`workers/audio_wake/audio_io.py`, `workers/stt_parser/transcriber.py`) | Plug/unplug TWS/headset while daemon runs; verify live FFT, double-clap, triple-clap, and shared-mic STT handoff |
| WASAPI Speaker Loopback Suppression (`PyAudioWPatch`) | Headless CI/tests inject loopback level directly | Yes (`workers/audio_wake/audio_io.py`) | Play loud music from laptop speakers and confirm double-clap detector suppresses false triggers |
| Win32 `GetForegroundWindow` / `SetForegroundWindow` & `SendInput` (`prev_hwnd`) | Automated tests verify `autotype` logic via headless simulation buffer | Yes (`src-tauri/crates/jarvis-core/src/window_win.rs`, `src-tauri/src/commands.rs`, `workers/productivity/autotype.py`) | Summon HUD via `Ctrl+Alt+Space` and clap from Notepad/Chrome; run Auto-Type and verify `prev_hwnd` focus restore + `Esc` kill-switch |
| Cursor-Monitor Placement, Multi-DPI & Sticky Window (`sticky-*`) | Playwright verifies `?sticky=1` layout in Chromium; WebView2 windowing requires Tauri runtime | Yes (`window_win.rs`, `commands.rs::open_sticky_card`, `capabilities/default.json`) | Move cursor across 100%/150% DPI monitors; detach a Sticky Holo card and verify transparency + close button |
| Windows Registry Auto-Start (`HKCU\...\Run`) & Tray Icons | Tested via `window_win.rs` non-registry checks; desktop tray requires Tauri binary | Yes (`window_win.rs`, `src-tauri/src/main.rs`) | Toggle auto-start in Settings GUI and verify registry key + Green/Cyan/Gray tray icons |
| Real `dxcam` / `mss` Multi-Monitor Region Screenshot | Automated tests verify headless synthetic/image path | Yes (`workers/productivity/screenshot.py`) | Capture fullscreen & drag-region screenshot on desktop and verify HUD hides cleanly (`150 ms`) |
| Live `Windows.Media.Ocr` & `pycaw` Audio/Brightness Controls | Smoke-tested on WinRT/Python; full desktop UI & laptop WMI brightness vary by OEM | Yes (`workers/vision/ocr.py`, `workers/productivity/win_controls.py`) | Capture text on screen via `"baca layar"` and toggle laptop volume/brightness |
| Live Google Calendar, Google Docs & Spotify OAuth2 Consents | Tested via `httpx.MockTransport`, PKCE loopback server, & real `CryptProtectData` DPAPI roundtrip | Yes (`workers/web_oauth/*`) | Run one-time desktop PKCE sign-in with real client IDs and verify `data/oauth.vault` token refresh |
| Optional Accelerator Models (`faster-whisper`, `Silero VAD ONNX`, `Piper TTS`, `yt-dlp`) | Core runs deterministically with installed Python 3.14 packages + pure-NumPy/ONNX fallbacks | Yes (`workers/stt_parser/*`, `workers/web_oauth/youtube.py`) | Optionally place `models/silero_vad.onnx`, Faster-Whisper INT8 cache, and Piper voice under `%LOCALAPPDATA%\JarvisZero\models\` |
| GPU Utilization Telemetry (NVML / Windows PDH) | Telemetry reports `gpu_percent: null` honestly (`N/A` in UI) when no PDH/NVML provider is active | Yes (`telemetry.rs`, `dev_bridge.py`) | Optionally wire NVML/PDH sensor if discrete GPU telemetry is desired |
