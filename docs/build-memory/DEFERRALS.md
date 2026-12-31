# Deferrals & Environment Gaps — JARVIS Zero

> Strictly separates what **IS verified** on the current Windows host (Python `3.14.3` + Node `v24.15.0` + Playwright Chromium) from what **MUST be verified** on a Rust-equipped Windows 10/11 desktop host (`Agent--deep-research-Workflow-Skills` grounding rule).

---

## 1. Host Toolchain Status: Rust & NSIS Verified via GitHub Actions

- **Observed Local Environment (`win32`):** `python 3.14.3`, `pytest 9.1.1`, `node v24.15.0`, `npm`, `vitest 2.1.9`, `vite 6.4.6`, `tsc 5.6.3`, and Playwright Chromium are installed locally. `cargo` and `rustc` are **NOT installed locally** on this workstation.
- **Verified on GitHub Actions (2026-12-31):**
  - `CI — JARVIS Zero` (`#52950199103`): **`verify-linux`** (`ubuntu-24.04`) and **`verify-windows`** (`windows-latest`) both passed **GREEN** — executing AST zero-`print()`, `pytest`, `tsc`, `vitest`, `vite build`, `cargo test -p jarvis-core` (including live supervisor crash recovery), and `cargo check`.
  - `Build Windows Desktop (Tauri v2 NSIS)` (`#52950199142`): **`build-windows-nsis`** (`windows-latest`) passed **GREEN** — compiling `jarvis-zero.exe`, bundling `workers/` & `skills/` resources, generating the NSIS installer + Portable ZIP, and uploading artifact `JARVIS-Zero-Windows-x64-Release` (`8.45 MB`).
- **Local Workstation Note:** Installing Rustup + MSVC Build Tools locally is only needed if you want to compile `.exe` offline on this PC instead of downloading the prebuilt GitHub Actions artifact.

---

## 2. Physical Windows 10/11 Hardware, Win32 & Live OAuth2 Checks

All worker pipelines and HUD interactions have been verified deterministically offline (`124/124` pytest, `14/14` Vitest, `61/61` v4.0 Playwright E2E). The following physical OS/hardware/live-credential integrations require manual verification on a physical Windows 10/11 workstation:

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
| Local `faster-whisper` & Optional Multilingual ONNX Model Download | `faster-whisper-1.2.1` + `ctranslate2-4.9.5` are installed, while model weights are NOT bundled in Git/NSIS installer to stay lightweight; headless tests skip network downloads (`JARVIS_STT_HEADLESS=1`) | Yes (`workers/stt_parser/model_manager.py`, `src/components/onboardingView.ts`) | On first launch, choose `tiny`/`base`/`small`/`medium` in Onboarding to download weights locally into `%LOCALAPPDATA%\JarvisZero\models\` (and verify offline STT accuracy after download) |
| Optional Extra Accelerators (`Silero VAD ONNX`, `Piper TTS`, `yt-dlp`) | Core runs deterministically with installed Python packages + pure-NumPy/ONNX fallbacks; TTS is silent-first (`tts_muted: true`) by default | Yes (`workers/stt_parser/*`, `workers/web_oauth/youtube.py`) | Optionally place `models/silero_vad.onnx` and Piper voice under `%LOCALAPPDATA%\JarvisZero\models\` |
| GPU Utilization Telemetry (NVML / Windows PDH) | Telemetry reports `gpu_percent: null` honestly (`N/A` in UI) when no PDH/NVML provider is active | Yes (`telemetry.rs`, `dev_bridge.py`) | Optionally wire NVML/PDH sensor if discrete GPU telemetry is desired |
