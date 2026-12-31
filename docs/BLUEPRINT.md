# Master Blueprint — JARVIS Windows (Zero-LLM / Zero AI API Key)

> **Status:** Hasil finalisasi **70 keputusan** dari 7 ronde `/grill-me` (`Q1`–`Q70`) + **Addendum Ekstensi Fase 5–7** (`Q71`–`Q78`)  
> **Target OS:** Windows 10/11 (x64, DPI-aware multi-monitor)  
> **Prinsip Inti:** 100% tanpa LLM, tanpa AI API key, offline-first, hot-standby instan, deterministik, visual *Iron Man Holo*

---

## 1. Arsitektur Sistem Tingkat Tinggi

Menggunakan **Tauri v2 (Rust + WebView2)** untuk antarmuka HUD holografis dan daemon inti, dipadukan dengan **8 Python Skill Workers + Central `dispatcher` terisolasi** dan folder plugin `skills/` berbasis izin.

```mermaid
flowchart TD
    subgraph OS["Windows 10/11 Host"]
        MIC["Default Mic (WASAPI + Hot-Plug)"]
        SPK["Speaker Loopback (Anti False-Trigger)"]
        CLIP["Clipboard & Active HWND"]
        SCR["Screen / Region Capture"]
    end

    subgraph CORE["Rust Core Daemon (Tauri)"]
        TRAY["System Tray (Hijau/Cyan/Abu)"]
        HOT["Global Hotkeys (Ctrl+Alt+Space, Esc Kill-Switch)"]
        TELEM["Telemetry Collector (CPU/GPU/Temp/Bat/Net/Workers)"]
        SUP["Worker Supervisor (9 Slots, Crash Isolation & Auto-Restart)"]
        IPC["NDJSON JSON-RPC 2.0 (stdio)"]
        DB[("SQLite WAL + FTS5 + Windows DPAPI oauth.vault")]
        VAULT[("Local Vault (Notes/Screenshots/DOCX/Clips/Exports/Trash)")]
    end

    subgraph UI["Tauri WebView2 — Iron Man Holo UI (7 Tab)"]
        DECK["Command Deck + ArcVisualizer + Floating Cards"]
        KNOW["Knowledge Explorer (BM25+SVD RAG, QA, Graph)"]
        AUTO["Automation Studio (Focus, Workspaces, Rules, DAG)"]
        DEV["Dev & Skills Center (Git/Ports, Logs, Skills SDK, Speaker ID)"]
        WIZ["Clap Training Wizard (3 Langkah)"]
        WRK["Workers & Action Log (8 Workers + Undo)"]
        SET["GUI Settings & OAuth2 Status"]
        PIN["Sticky Holo Cards (sticky-*) & Custom Toasts"]
    end

    subgraph WORKERS["Isolated Python Workers & Dispatcher (workers/)"]
        WDISP["dispatcher (CommandDispatcher + PluginManager)"]
        WAUDIO["audio_wake (DSP+MFCC, Speaker ID, Triple-Clap/Snap)"]
        WSTT["stt_parser (Silero VAD 2s, Whisper/Acoustic STT, Parser 3-Lapis, Context, TTS)"]
        WPROD["productivity (Notes, Reminders, Clipboard, Vault, DOCX, Auto-Type, Analytics, WinControls, Macros)"]
        WVIS["vision (Windows.Media.Ocr + OpenCV/zxing-cpp QR)"]
        WWEB["web_oauth (httpx/BS4/trafilatura, yt-dlp, GCal/GDocs/Spotify DPAPI)"]
        WKNOW["knowledge (Chunker, BM25+SVD RAG, Extractive QA, Graph, Dedupe)"]
        WAUTO["automation (Proactive Triggers, Focus Pomodoro, Workspaces, DAG)"]
        WDEV["devtools (Git, Ports, Processes, Log Tail, Safe Script Runner)"]
    end

    MIC --> WAUDIO
    SPK --> WAUDIO
    CLIP --> WPROD
    SCR --> WVIS
    CORE <--> IPC
    IPC <--> WDISP
    IPC <--> WORKERS
    WDISP --> WORKERS
    CORE <--> UI
    CORE <--> DB
    WPROD <--> VAULT
    WKNOW <--> VAULT
    SUP --> WORKERS
```

### Struktur Direktori Aplikasi & Data Lokal

```text
%LOCALAPPDATA%\JarvisZero\
├── bin\                      # Executable Tauri + portable Python runtime
├── models\                   # Faster-Whisper INT8 (base/small), Silero VAD ONNX, Piper TTS
├── skills\                   # Folder drop-in plugin (manifest.json + skill.py)
├── config\
│   ├── settings.sqlite       # Seluruh setting GUI (clap, STT, focus, speaker ID, rules)
│   ├── clap_profile.json     # Sidik jari spektral/MFCC hasil wizard training
│   └── speaker_profile.json  # Profil verifikasi suara MFCC+delta (Fase 7)
├── data\
│   ├── jarvis.db             # SQLite WAL + FTS5 (Fase 1-7 tables)
│   └── oauth.vault           # Token OAuth2 terenkripsi Windows DPAPI (GCal, GDocs, Spotify)
└── Vault\                    # Folder lokal yang mudah diakses/dibuka di Explorer
    ├── notes\                # Catatan Markdown asli (#tag, timestamp)
    ├── screenshots\          # Capture full screen & drag region
    ├── docs\                 # Output Word (.docx)
    ├── clips\                # Snapshot gambar/teks clipboard yang dipin/disimpan
    ├── exports\              # CSV/JSON/Markdown/QR hasil fetch web & analisa
    └── trash\                # Soft-delete internal untuk dukungan Undo
```

---

## 2. Alur Eksekusi Voice, Wake Trigger & State Machine

```mermaid
stateDiagram-v2
    [*] --> Standby: Auto-start Windows (Tray Hijau, UI Hidden)
    Standby --> Listening: Prok-Prok Valid / Ctrl+Alt+Space / Tray Click
    Listening --> Processing: Silero VAD 2.0s Hening / Enter
    Listening --> StayIdle: Esc / Cancel / No-Speech (<0.4s)
    Processing --> Confirming: Aksi Risiko Sedang/Tinggi
    Confirming --> Executing: Klik Ya / Ucap Ya / Countdown 3s (Sedang)
    Confirming --> StayIdle: Batal / Esc
    Processing --> SlotFilling: Parameter Kurang Lengkap
    SlotFilling --> Listening: Prompt Slot Hilang
    Processing --> Disambiguate: Confidence Rendah (Top-3 Chips)
    Disambiguate --> Executing: Klik / Ucap "Satu/Dua/Tiga"
    Processing --> Executing: Confidence Tinggi (Single / Chained Queue)
    Executing --> StayIdle: Render Holo Card + SFX/TTS
    StayIdle --> Listening: Bicara Ulang / Prok-Prok (Interrupt)
    StayIdle --> Standby: Ucap "tutup/tidur/selesai/diam" / Close
```

---

## 3. Ringkasan Skema Database (`jarvis.db` — SQLite WAL + FTS5)

| Tabel | Fase | Fungsi Utama |
| :--- | :--- | :--- |
| `notes` + `notes_fts` | 1–3 | Metadata catatan Markdown di `Vault/notes/`, judul otomatis, `#tag`, full-text search |
| `reminders` | 1–3 | Waktu target UTC ISO-8601, rule pengulangan, status (`pending/missed/done/snoozed`), link file/URL |
| `clipboard_items` + `clip_fts` | 1–3 | Rolling max 500 item (teks/URL/gambar/path), SHA-256 dedupe, flag `pinned`, skip sensitif |
| `file_index` + `file_fts` | 1–3 | Indeks ganda: `Vault/` + folder read-only (`Downloads`, `Documents`, `Desktop`) lengkap dengan trigger `file_au` |
| `action_log` | 1–7 | Riwayat perintah, status, durasi, error, payload `undo_state` JSON (`undone` guard) |
| `macros` | 4 | Definisi routine multi-langkah dari GUI Automation/Macro Builder |
| `web_monitors` | 4 | Daftar URL yang dipantau berkala (status, latency, SSL expiry, alert) |
| `app_aliases` | 4 | Indeks Start Menu/installed apps + alias kustom user |
| `knowledge_chunks` + `knowledge_fts` | 5 | Semantic chunks (`~350` kata, overlap `60`) dari Vault beserta heading & `#tags` |
| `knowledge_vectors` | 5 | Dense SVD/LSA vector blob (`ON DELETE CASCADE` ke `knowledge_chunks`) |
| `knowledge_links` | 5 | Graph `[[wiki-links]]`, `#tags`, dan co-occurrence antar dokumen |
| `automation_rules` | 6 | Aturan pemicu proaktif (`active_window`, `cpu_gt`, `ram_gt`, `battery_lt`, `idle_s`, `clipboard_regex`) |
| `focus_sessions` | 6 | Log sesi Pomodoro Focus Shield, durasi aktual, dan jumlah distraksi |
| `workspace_snapshots` | 6 | Snapshot aplikasi & URL terbuka untuk restore workspace instan |
| `workflows` & `workflow_runs` | 6 | Definisi DAG workflow bercabang + jejak eksekusi (pruned max 200 baris) |
| `speaker_profiles` | 7 | Centroid MFCC+delta & threshold verifikasi suara |
| `skill_registry` | 7 | Status aktif & izin sandbox plugin `skills/*/manifest.json` |
| `context_history` | 7 | Stack konteks persisten (pruned max 50 baris) |

---

## 4. Matriks Keputusan Lengkap (`Q1`–`Q70` Terkunci + Addendum `Q71`–`Q78`)

<details>
<summary>Klik untuk membuka daftar lengkap Q1–Q78</summary>

| # | Area | Keputusan Terkunci |
| :--- | :--- | :--- |
| Q1 | Runtime & UI | Tauri (Rust + WebView2 UI) + Python sidecar ringan |
| Q2 | Budget Standby | Hot standby 200–400 MB RAM demi respon 0 detik (lazy imports & on-demand low-freq workers) |
| Q3 | Topologi Proses | Modular multi-service (daemon inti + 8 worker terpisah + dispatcher) |
| Q4 | Startup & Distribusi | Auto-start Windows di System Tray + build portable folder/`.exe` / NSIS |
| Q5 | Storage Lokal | Hybrid: SQLite WAL + FTS5 + folder Vault biasa |
| Q6 | Konfigurasi | Full lewat GUI Settings di dalam UI Jarvis |
| Q7 | Offline vs Online | Strict Offline-First; internet hanya saat butuh web/Google/Spotify |
| Q8 | Bahasa Perintah | Campuran santai Indonesia + Inggris (code-switching) |
| Q9 | Izin Aksi | Tiered Safety (aman instan, medium 3s countdown, berisiko konfirmasi eksplisit) |
| Q10 | Backup & Sync | Lokal di laptop saja tanpa fitur sync khusus |
| Q11 | Clap Engine | Hybrid DSP gate + profil spektral/MFCC lokal (1–4 kHz) |
| Q12 | Training Flow | Wizard visual GUI: 3s noise → 8x tepuk 2x → live match test |
| Q13 | False Positive Guard | Jendela 150–650 ms, cooldown 1.5s, WASAPI loopback suppression |
| Q14 | Trigger Cadangan | `Ctrl+Alt+Space` + klik System Tray |
| Q15 | Mic Handling | Ikuti Default Mic Windows + hot-plug aman |
| Q16 | Tepuk Saat Terbuka | Potong/re-trigger mode dengar baru (interupsi TTS) |
| Q17 | Indikator Privasi | Cukup System Tray saja (Hijau/Cyan/Abu) |
| Q18 | Fullscreen / Game | Tetap aktif penuh di atas semua jendela |
| Q19 | Multi-Monitor | Muncul di monitor tempat kursor berada (DPI-aware) |
| Q20 | Sensitivitas Ruangan | Otomatis adaptif mengikuti noise floor ruangan |
| Q21 | STT Engine | Faster-Whisper `base`/`small` CTranslate2 INT8 + fallback akustik deterministik |
| Q22 | Akselerasi STT | Hot-load CPU INT8 (atau CUDA/DirectML jika tersedia) |
| Q23 | VAD Engine | Silero VAD (ONNX ~2 MB) + fallback RMS/ZCR |
| Q24 | UX Timer Hening | Countdown ring 2.0s→0s; lanjut bicara reset; Enter kirim, Esc batal |
| Q25 | Preview Live | Teks interim samar saat bicara + teks final terkunci |
| Q26 | Noise/Salah Bangun | Filter durasi ≥0.4s + no-speech prob → diam & kembali standby |
| Q27 | SFX & TTS | Efek sci-fi subtle + TTS offline Piper/SAPI5 (bisa di-Mute) |
| Q28 | Stay-Open | Full Stay-Open sampai ucap `"tutup/tidur/selesai/diam"` / close |
| Q29 | Chained Commands | Didukung penuh (`terus`, `lalu`, `kemudian`, `sama`, `dan`) |
| Q30 | Hybrid Input | Input bar selalu menerima suara & ketikan langsung |
| Q31 | Parser Pipeline | 3 lapis: Regex/Rule → fuzzy Damerau-Levenshtein/`rapidfuzz` → TF-IDF + Logistic Regression |
| Q32 | Slot Extraction | Extractor ID/EN (waktu natural, URL, path, app, teks, urutan, `#tag`) |
| Q33 | Context Memory | Stack 10 item terakhir (`ini/itu/yang tadi/barusan`) |
| Q34 | Perintah Ambigu | 3 suggestion chips + skor confidence (klik / ucap 1–3) |
| Q35 | Slot Filling | Multi-turn ringan menanyakan slot yang hilang |
| Q36 | Macro / Routine | Macro Builder di tab Automation |
| Q37 | Undo & Log | Searchable action log + Undo 1 klik / `"batalin tadi"` |
| Q38 | Konfirmasi | Countdown 3s (risiko sedang); wajib klik/`ya` (destruktif, `dev.run_script`, & auto-type >100 char) |
| Q39 | Error Recovery | Self-diagnostic toast + Coba Lagi / Settings / Copy Error |
| Q40 | Ekstensibilitas | Modular registry + folder drop-in `skills/` (`manifest.json` + izin sandbox) |
| Q41 | Estetika UI | True Iron Man Holo (grid, arc ring, chamfer/hex, cyan-blue glow) |
| Q42 | Standby UI | 100% tersembunyi di System Tray |
| Q43 | Layout Active HUD | Full floating Command Deck 7-tab di tengah layar |
| Q44 | Kartu File/Hasil | Draggable, thumbnail, badge, quick action bar lengkap |
| Q45 | Seleksi & Transfer | Badge `[1][2][3]` suara + panah/Enter + klik + drag-and-drop keluar |
| Q46 | Focus Stealing | Selalu ambil fokus keyboard saat HUD muncul + simpan `prev_hwnd` |
| Q47 | Motion & Visualizer | Waveform/Arc FFT 60fps real-time + spring halus (GPU-light saat diam) |
| Q48 | Telemetry Strip | Lengkap: CPU, RAM, Jarvis RAM, GPU, suhu/baterai, net up/down, Focus pill & workers |
| Q49 | Card Pinning | Detach kartu jadi semi-transparent sticky widget (`sticky-*` / dock) |
| Q50 | Notifikasi Reminder | Custom Jarvis toast (Snooze 5m/15m/1j, Selesai, Buka, Chime) |
| Q51 | Reminders Engine | Daemon + SQLite UTC ISO-8601 tahan reboot/sleep + recurring + missed alerts |
| Q52 | Notes Engine | Markdown asli di `Vault/notes/` + FTS5 + auto-judul/`#tag` |
| Q53 | Clipboard Engine | Watcher real-time max 500, SHA-256 dedupe, pin retention, skip sensitif |
| Q54 | Screenshot Modes | Full screen & Drag region (`regionSelector.ts`) dengan jeda sembunyi HUD 150ms |
| Q55 | File Vault Search | Dual index: `Vault/` + folder read-only (Downloads/Docs/Desktop) + Everything CLI opsional |
| Q56 | Tanya File (0-LLM) | Metadata, preview, regex search, TF-IDF keywords, konversi/aksi |
| Q57 | Word Generator | `python-docx` + 4 template (Rapat, Laporan, Surat, Tabel) |
| Q58 | Auto-Type | Simulasi ketikan huruf demi huruf (`SendInput`), pulihkan `prev_hwnd`, `Esc` stop |
| Q59 | OCR Engine | `Windows.Media.Ocr` bawaan OS (0 MB download) |
| Q60 | QR Scanner | `zxing-cpp` / `cv2.QRCodeDetector` layar/area/clipboard + warning URL mencurigakan + generator |
| Q61 | Cek Status Web | HTTP, latency, redirect (`<=5`), DNS/IP, SSL expiry + pantau berkala |
| Q62 | Fetch Website | `httpx` + `trafilatura`/`beautifulsoup4` (`<=5 MB`) → MD/CSV/JSON/DOCX |
| Q63 | Baca Google | Zero AI API via DuckDuckGo/SearXNG/HTML parser atau GCSE → 5 kartu |
| Q64 | Google Calendar | OAuth2 penuh (baca/buat/ubah/hapus event) via DPAPI `oauth.vault` |
| Q65 | Google Docs | OAuth2 penuh (baca/append/buat doc) via DPAPI `oauth.vault` |
| Q66 | Spotify | Web API OAuth2 penuh (cari, putar, kontrol, volume, Now Playing) |
| Q67 | YouTube | `yt-dlp` / scraper JSON (0 API key) → kartu `[1][2][3]` |
| Q68 | Analisa Ringan | CSV/Excel stats & mini-chart, teks stats, JSON formatter, diff, hash |
| Q69 | Kontrol Windows | App index, volume (`pycaw`), brightness, lock/sleep, Wi-Fi/BT, timer/stopwatch, kill hang |
| Q70 | Roadmap | Bertahap dari Core+Clap hingga Full Suite (diperluas ke 7 Fase `T1`–`T36`) |
| Q71 | Hybrid Semantic RAG | Chunking semantik + BM25 (`knowledge_fts`) + NumPy SVD (`knowledge_vectors`) via RRF |
| Q72 | Extractive QA | Scoring kalimat deterministik lintas chunk dengan sitasi `[1][2]` file & baris |
| Q73 | Knowledge Graph | Ekstraksi `[[wiki-links]]` & `#tags`, backlinks, `watchdog` & detektor duplikat SHA-256/Jaccard |
| Q74 | Proactive & Focus | Aturan pemicu OS/window/resource + Focus Shield Pomodoro + Workspace snapshots |
| Q75 | DAG Workflows | Eksekutor workflow bercabang kondisional, interpolasi variabel & deteksi siklus |
| Q76 | Speaker ID & Gestur | Verifikasi suara MFCC+delta + gestur aditif `triple_clap` (`<=900ms`) & `snap_pair` |
| Q77 | DevTools Center | Git status/log/diff/branch, listening ports, proses, log tailer & script runner berizin |
| Q78 | Sandboxed Skills SDK | Discovery `skills/*/manifest.json`, allowlist izin ketat, bundled `quick_calc` & `password_gen` |

</details>
