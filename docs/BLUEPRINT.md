# Master Blueprint — JARVIS Windows (Zero-LLM / Zero AI API Key)

> **Status:** Hasil finalisasi **70 keputusan** dari 7 ronde `/grill-me`  
> **Target OS:** Windows 10/11 (x64, DPI-aware multi-monitor)  
> **Prinsip Inti:** 100% tanpa LLM, tanpa AI API key, offline-first, hot-standby instan, deterministik, visual *Iron Man Holo*

---

## 1. Arsitektur Sistem Tingkat Tinggi

Menggunakan **Tauri (Rust + WebView2)** untuk antarmuka HUD holografis dan daemon inti, dipadukan dengan **Python Sidecar / Worker terisolasi per domain skill** agar crash satu skill tidak menjatuhkan asisten.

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
        SCHED["Persistent Scheduler (Reminders & Web Watch)"]
        TELEM["Telemetry Collector (CPU/GPU/Temp/Bat/Net/Workers)"]
        SUP["Worker Supervisor (Crash Isolation & Auto-Restart)"]
        IPC["Local IPC Bus (Named Pipe / JSON-RPC)"]
        DB[("SQLite + FTS5 + Windows DPAPI Tokens")]
        VAULT[("Local Vault (Notes/Screenshots/DOCX/Clips/Exports)")]
    end

    subgraph UI["Tauri WebView2 — Iron Man Holo UI"]
        DECK["Full Floating Command Deck (Always on Top)"]
        CARDS["Interactive Floating File/Result Cards"]
        PIN["Pinned Sticky Holo Cards (Semi-Transparent)"]
        TOAST["Custom Jarvis Toast & Confirm Cards"]
        SET["GUI Settings & Clap Training Wizard"]
    end

    subgraph WORKERS["Isolated Python Skill Workers"]
        WAUDIO["Audio/Wake Worker (DSP+MFCC, Silero VAD, Faster-Whisper INT8)"]
        WPARSE["Intent & Context Worker (Regex + rapidfuzz + TF-IDF/LR + Slots)"]
        WPROD["Productivity Worker (Notes, Vault, DOCX, Auto-Type, Diff/Stats)"]
        WVIS["Vision Worker (Windows.Media.Ocr + zxing-cpp QR)"]
        WWEB["Web & OAuth Worker (httpx, trafilatura, yt-dlp, GCal/GDocs/Spotify)"]
    end

    MIC --> WAUDIO
    SPK --> WAUDIO
    CLIP --> CORE
    SCR --> WVIS
    CORE <--> IPC
    IPC <--> WORKERS
    CORE <--> UI
    CORE <--> DB
    WPROD <--> VAULT
    SUP --> WORKERS
```

### Struktur Direktori Aplikasi & Data Lokal

```text
%LOCALAPPDATA%\JarvisZero\
├── bin\                      # Executable Tauri + portable Python runtime
├── models\                   # Faster-Whisper INT8 (base/small), Silero VAD ONNX, Piper TTS
├── skills\                   # Folder drop-in plugin (manifest.json + worker script)
├── config\
│   ├── settings.sqlite       # Seluruh setting GUI (alias, macro, preset, sensitivitas)
│   └── clap_profile.json     # Sidik jari spektral/MFCC hasil wizard training
├── data\
│   ├── jarvis.db             # SQLite + FTS5 (index file, notes, reminder, clipboard, log, undo)
│   └── oauth.vault           # Token OAuth2 terenkripsi Windows DPAPI (GCal, GDocs, Spotify)
└── Vault\                    # Folder lokal yang mudah diakses/dibuka di Explorer
    ├── notes\                # Catatan Markdown asli (#tag, timestamp)
    ├── screenshots\          # Capture full screen & drag region
    ├── docs\                 # Output Word (.docx)
    ├── clips\                # Snapshot gambar/teks clipboard yang dipin/disimpan
    ├── exports\              # CSV/JSON/Markdown hasil fetch web & analisa
    └── trash\                # Soft-delete internal untuk dukungan Undo
```

---

## 2. Alur Eksekusi Voice, Wake Trigger & State Machine

```mermaid
stateDiagram-v2
    [*] --> Standby: Auto-start Windows (Tray Hijau, UI Hidden)
    Standby --> Listening: Prok-Prok Valid / Ctrl+Alt+Space / Tray Click
    Listening --> Processing: Silero VAD 2.0s Hening / Enter
    Listening --> Standby: Esc / Cancel / No-Speech (<0.4s)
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

### Detail Pipeline Audio & "Prok Prok"
1. **Continuous Ambient Adaptation (Q20):** Worker audio menghitung *noise floor* dinamis secara berkelanjutan.
2. **Loopback Suppression (Q13):** WASAPI loopback memantau volume speaker laptop; ambang batas tepukan dinaikkan saat musik/video berbunyi keras.
3. **Hybrid Clap Gate (Q11):**
   - Lonjakan transien tajam (durasi ~50–150 ms)
   - Dominasi energi pita frekuensi `1 kHz – 4 kHz`
   - Cosine similarity / jarak vektor MFCC terhadap `clap_profile.json`
   - Jendela 2 ketukan `150–650 ms` dengan cooldown `1.5 detik`
4. **Guided Training Wizard di GUI (Q12):**
   - Rekam noise ruangan 3 detik → Tepuk 2x sebanyak 8 kali → Test bench live dengan skor kecocokan (%) sebelum disimpan.
5. **Re-trigger Behavior (Q16):** Tepuk 2x saat HUD terbuka langsung memotong TTS/output dan memulai sesi dengar baru.
6. **Hot-Plug & Fallback (Q14, Q15):** Otomatis mengikuti Windows Default Mic dan bertahan saat TWS/headset dicabut; hotkey cadangan `Ctrl+Alt+Space` + klik System Tray.
7. **Fullscreen Policy (Q18):** Tetap aktif di atas semua jendela termasuk game/presentasi.

### Pipeline Speech-to-Text (STT) & Jeda 2 Detik
- **Engine (Q21, Q22):** `faster-whisper` (`base` INT8 default agar tetap dalam budget **200–400 MB hot-standby**; opsi `small` tersedia di Settings) warm di RAM dengan akselerasi CPU INT8 / GPU CUDA bila tersedia.
- **VAD (Q23, Q24):** `Silero VAD` ONNX (~2 MB) + fallback RMS energy. Countdown ring visual `2.0s → 0s` mengecil di HUD; lanjut bicara me-reset timer; `Enter` kirim instan; `Esc` batalkan.
- **Live Preview (Q25):** Rolling chunked partial decode (~0.8s sliding window) tampil samar saat bicara, lalu dikunci dengan hasil final setelah hening 2 detik.
- **No-Speech Guard (Q26):** Filter durasi minimal `0.4s` + `no_speech_prob` tinggi → diam dan kembali menunggu tanpa mengganggu.
- **Audio Feedback (Q27):** Efek suara sci-fi subtle (wake, lock, done, error) + TTS offline (`Piper TTS` / Windows SAPI fallback) yang bisa di-toggle Mute.

---

## 3. Otak Parser Zero-LLM & Alur Agentic

```mermaid
flowchart LR
    IN["Teks STT / Ketik Hybrid"] --> SPLIT["Chained Splitter ('terus/lalu/kemudian/sama/dan')"]
    SPLIT --> L1["Lapis 1: Exact Rule & Regex (Instan)"]
    L1 -- Miss --> L2["Lapis 2: Fuzzy Matching rapidfuzz (Tahan Typo)"]
    L2 -- Miss --> L3["Lapis 3: TF-IDF + Logistic Regression (<1 ms)"]
    L1 -- Hit --> SLOT["Slot Extractor ID/EN (Waktu, App, URL, File, Nomor)"]
    L2 -- Hit --> SLOT
    L3 -- Hit --> SLOT
    SLOT --> CTX["Short-Term Context Stack (10 Item Terakhir)"]
    CTX --> GATE{"Cek Confidence & Slot"}
    GATE -- "Lengkap & Tinggi" --> SAFE{"Tiered Safety"}
    GATE -- "Slot Kurang" --> ASK["Multi-Turn Slot Filling"]
    GATE -- "Ambigu" --> CHIP["Top-3 Suggestion Chips (1/2/3)"]
    SAFE -- Aman --> EXEC["Eksekusi Worker Queue"]
    SAFE -- Sedang --> CD["Countdown Confirm 3s"]
    SAFE -- Destruktif --> REQ["Wajib Klik Ya / Ucap Ya"]
```

- **Context Stack 10 Item (Q33):** Memahami *"simpen ini"*, *"buka yang tadi"*, *"copy hasilnya"*, *"masukin screenshot barusan ke Word"*.
- **Macro / Routine Builder (Q36):** Rangkai beberapa aksi dalam satu perintah melalui GUI Settings (contoh: *"mode kerja"* → buka VS Code + Chrome + Spotify + tampilkan Google Calendar hari ini).
- **Undo & Log Eksekusi (Q37):** Searchable history + perintah *"batalin tadi"* / tombol Undo 1-klik untuk aksi reversible (notes, reminder, rename, soft-delete Vault).
- **Self-Diagnostics (Q39):** Pesan error manusiawi + tombol 1-klik *Coba Lagi*, *Buka Settings*, *Copy Error*.
- **Plugin Drop-in (Q40):** Folder `skills/` berbasis `manifest.json` untuk menambah perintah & worker baru tanpa menyentuh core daemon.

---

## 4. Desain UI *True Iron Man Holo*

- **Tema Visual (Q41):** Grid halus transparan, reactive **Arc Ring** FFT 60fps, sudut border *chamfer/hexagon*, glow cyan-biru, tipografi monospace-sans tajam (auto GPU-light saat diam).
- **Standby State (Q42, Q17):** 100% tersembunyi di System Tray (Hijau = Standby, Cyan = Dengar, Abu = Mute). Layar bersih tanpa overlay.
- **Active Layout (Q43, Q19, Q46):** **Full floating Command Deck** di tengah monitor tempat kursor mouse berada (DPI-aware), selalu mengambil fokus keyboard saat muncul agar langsung siap navigasi (`Enter`/`Esc`/panah/ketik).
- **Hybrid Input Bar (Q30):** Selalu menerima suara sekaligus ketikan langsung.
- **Full Live Telemetry Strip (Q48):** CPU, RAM (total & Jarvis), **GPU, suhu/baterai, speed jaringan up/down, dan status daftar background worker aktif** (di-poll hanya saat HUD terlihat).
- **Interactive Floating Cards (Q44, Q45, Q49):**
  - Thumbnail preview (gambar, PDF, DOCX, CSV, kode) + badge ukuran/tanggal/tipe + nomor badge `[1] [2] [3]`
  - Multi-select: ucap *"pilih nomor dua"*, panah + Enter, klik mouse, **drag-and-drop keluar ke WhatsApp/Explorer/Browser**
  - Quick actions: Buka, Copy Path, Explorer, Pin, Kirim ke Word/Auto-Type, Hapus (soft-delete)
  - **Pin / Tempel di Layar:** Setiap kartu bisa di-detach sebagai *Sticky Holo Card* semi-transparan di desktop meski HUD utama ditutup
- **Notifikasi Reminder (Q50):** Custom Jarvis floating toast card dengan *Snooze 5m/15m/1j*, *Selesai*, *Buka File/Link*, + chime lembut.

---

## 5. Ringkasan Skema Database (`jarvis.db` — SQLite + FTS5)

| Tabel | Fungsi Utama |
| :--- | :--- |
| `notes` + `notes_fts` | Metadata catatan Markdown di `Vault/notes/`, judul otomatis, `#tag`, full-text search |
| `reminders` | Waktu target, rule pengulangan (`RRULE`-like), status (`pending/missed/done/snoozed`), link file/URL |
| `clipboard_items` + `clip_fts` | Rolling max 500 item (teks/URL/gambar/path), hash dedupe, flag `pinned`, skip sensitif |
| `file_index` + `file_fts` | Indeks ganda: `Vault/` + folder read-only (`Downloads`, `Documents`, `Desktop`) |
| `action_log` | Riwayat perintah, status, durasi, error, payload `undo_state` JSON |
| `macros` | Definisi routine multi-langkah dari GUI Macro Builder |
| `web_monitors` | Daftar URL yang dipantau berkala (status, latency, SSL expiry, alert) |
| `app_aliases` | Indeks Start Menu/installed apps + alias kustom user |

---

## 6. Spesifikasi Domain Fitur & Integrasi

### Produktivitas & Vision (100% Lokal)
- **Reminders (Q51):** Daemon SQLite tahan reboot/sleep; reminder terlewat muncul saat laptop menyala; dukung jadwal berulang.
- **Notes (Q52):** File Markdown asli + index FTS5 + auto-judul/timestamp/`#tag` + perintah append cepat.
- **Clipboard (Q53):** Watcher real-time max 500 item, dedupe, pin, filter konten sensitif (pattern password/key/window password manager).
- **Screenshot (Q54):** 2 mode fokus — **Full Screen** dan **Drag Region** — auto-sembunyikan HUD sejenak, simpan ke `Vault/screenshots/`, auto-copy, munculkan floating card.
- **File Vault & "Tanya File Ini" (Q55, Q56):** Dual index (plus integrasi Everything CLI opsional). Analisa zero-LLM: metadata, halaman/jumlah kata, preview isi, cari kata/regex di dalam file, top-keywords TF-IDF, konversi & kirim ke Word/Auto-Type.
- **Word `.docx` Generator (Q57):** `python-docx` dengan 4 template (Catatan Rapat, Laporan, Surat/Umum, Tabel dari CSV/Clipboard).
- **Auto-Type / "Ngetik" (Q58):** Simulasi ketikan karakter demi karakter (`SendInput`) dengan kecepatan yang bisa diatur, **kembalikan fokus ke `prev_hwnd` sebelumnya**, dan global emergency stop `Esc`. (Wajib konfirmasi >100 karakter sesuai Q38.)
- **OCR / "Baca Layar" (Q59):** `Windows.Media.Ocr` bawaan OS (0 MB download tambahan, sangat cepat, dukung ID & EN).
- **QR Scanner (Q60):** `zxing-cpp` dari layar/area/clipboard → kartu hasil dengan tombol Copy, Buka URL (dengan peringatan shortener/link mencurigakan), Simpan ke Vault.

### Web, Data, Analisa Ringan & Sistem Windows
- **Cek Status Website (Q61):** HTTP status, latency (ms), redirect chain, DNS/IP, SSL expiry + mode *"pantau web ini"*.
- **Fetch Website (Q62):** `httpx` + `trafilatura`/`selectolax` ekstrak teks bersih, judul, link, tabel HTML → export ke Markdown/CSV/JSON/Word.
- **Baca Google (Q63):** Zero AI API via DuckDuckGo/SearXNG/HTML parser atau Google Custom Search API (opsional) → 5 kartu hasil dengan snippet + tombol Buka/Fetch/Baca.
- **Google Calendar OAuth2 Penuh (Q64):** Baca, buat, ubah, hapus event lewat suara (token lokal terenkripsi DPAPI).
- **Google Docs OAuth2 Penuh (Q65):** Cari, baca isi, append catatan lewat suara, dan buat Google Doc baru langsung.
- **Spotify Web API OAuth2 Penuh (Q66):** Cari judul lagu & langsung putar, kontrol playback/volume, dan kartu *Now Playing*.
- **YouTube (Q67):** Pencarian via `yt-dlp` (0 API key) → kartu thumbnail/durasi `[1][2][3]` untuk putar di browser atau audio background ringan.
- **Analisa Ringan (Q68):** Statistik CSV/Excel/tabel clipboard (`sum`, `avg`, `min`, `max`, `count`, `median`, mini-chart HUD), statistik teks (kata, waktu baca, frekuensi), JSON formatter/validator, diff 2 teks, hash/ukuran file.
- **Kontrol Windows (Q69):** Auto-index Start Menu & alias, volume/mute, brightness, lock/sleep, Wi-Fi/BT toggle, timer/stopwatch, kill hung app, status baterai/jaringan.

---

## 7. Catatan Teknis Kritis & Trade-Off (Wajib Dijaga Saat Build)

> [!IMPORTANT]
> **1. Penanganan Fokus Jendela (`prev_hwnd`) untuk Auto-Type**  
> Karena HUD selalu mengambil fokus keyboard saat muncul (Q46), daemon Rust **wajib menyimpan `prev_hwnd = GetForegroundWindow()` tepat sebelum HUD tampil**. Saat perintah Auto-Type dijalankan, Jarvis harus memulihkan fokus ke `prev_hwnd` (+ jeda ~80 ms) sebelum mengirim ketikan karakter per karakter (Q58).

> [!WARNING]
> **2. Budget Hot-Standby 200–400 MB vs Faster-Whisper + WebView2**  
> - `faster-whisper base` (INT8) + `Silero VAD` memakan ~180–240 MB RAM. Model `small` bisa naik ke ~400–500 MB. Default gunakan **`base` INT8**, dan sediakan toggle `small` di Settings.  
> - Jendela WebView2 hanya di-render aktif saat HUD terbuka; polling telemetry GPU/net/temp otomatis di-pause ketika HUD sembunyi di tray.

> [!NOTE]
> **3. Live Transcript Preview (Q25) dengan Faster-Whisper (Q21)**  
> Karena Faster-Whisper bukan streaming model murni, *interim preview* dilakukan dengan **rolling partial decode setiap ~0.8 detik** di buffer suara saat ini (sangat cepat pada CPU modern dengan INT8 `base`), lalu ditimpa dengan decode final setelah jeda hening 2.0 detik.

> [!NOTE]
> **4. Game Fullscreen Eksklusif**  
> `WS_EX_TOPMOST` selalu muncul di atas desktop, presentasi, dan game *borderless fullscreen*. Untuk game *exclusive fullscreen* (DX12/Vulkan), mengambil fokus keyboard (Q46) bisa me-minimize game sementara. Sediakan toggle cepat di System Tray bila sewaktu-waktu sedang main kompetitif.

> [!TIP]
> **5. Keamanan Kredensial OAuth2 Tanpa Cloud Sync**  
> Google Calendar, Google Docs, dan Spotify memakai OAuth2 desktop loopback lokal (bukan AI API key). Token `refresh_token` disimpan terenkripsi dengan **Windows DPAPI** di `oauth.vault`, sehingga aman dan tetap 100% lokal di laptopmu.

---

## 8. Roadmap Eksekusi (4 Fase — Sesuai Q70)

```mermaid
flowchart LR
    P1["Fase 1: Core Tauri Holo HUD + Clap Trigger + Training Wizard + Tray"]
    P2["Fase 2: Faster-Whisper + Silero VAD 2s + Parser 3-Lapis + Context/Chained"]
    P3["Fase 3: Notes, Reminder, Clipboard, Screenshot, Vault, OCR, QR, Word, Auto-Type"]
    P4["Fase 4: Web/Fetch/Search, GCal/GDocs/Spotify OAuth2, YouTube, Telemetry, Macro"]
    P1 --> P2 --> P3 --> P4
```

| Fase | Deliverable Utama | Kriteria Selesai (Done) |
| :--- | :--- | :--- |
| **Fase 1** | Skeleton Tauri + Rust daemon + System Tray + Hotkey `Ctrl+Alt+Space` + **Iron Man Holo HUD** (Arc Ring FFT, Command Deck) + Python Audio Worker (DSP/MFCC Clap Detector + Auto Noise Floor + Loopback Check) + **GUI Clap Training Wizard** | Tepuk 2x akurat membuka HUD di monitor kursor, training tersimpan di `clap_profile.json`, tetap stay sampai tombol Close/Esc |
| **Fase 2** | `Faster-Whisper base INT8` hot-standby + `Silero VAD` 2.0s countdown ring + live rolling preview + SFX/Piper TTS + **Parser 3-Lapis** (`Regex` → `rapidfuzz` → `TF-IDF/LR`) + Slot Extractor ID/EN + Context Stack 10 item + Chained Commands + Tiered Safety + Undo Log | Bicara natural ID/EN → jeda 2s auto-jalan → paham "tutup", "batalin tadi", "pilih nomor 2", dan perintah berantai `"terus/lalu"` |
| **Fase 3** | SQLite + FTS5 + Reminders tahan reboot + Custom Toast + Notes Markdown + Clipboard Watcher (500 item, skip sensitif) + Screenshot (Full & Drag) + Vault + Dual Index + Interactive Drag-Out Cards + Pin Sticky Cards + `Windows.Media.Ocr` + `zxing-cpp` QR + `python-docx` 4 template + `SendInput` Auto-Type (`Esc` kill-switch) | Seluruh alur produktivitas harian bekerja 100% offline dengan kartu holografis melayang yang bisa dipin & di-drag keluar |
| **Fase 4** | Status Web & Monitor + `httpx`/`trafilatura` Fetch + Search 5 Kartu + **Google Calendar OAuth2** + **Google Docs OAuth2** + **Spotify Web API OAuth2** + YouTube `yt-dlp` + Toolkit Analisa Ringan (CSV/Stats/JSON/Diff/Hash) + Windows System Controls + Full Telemetry (CPU/GPU/Temp/Bat/Net/Workers) + GUI Macro Builder + Drop-in `skills/` + Packaging Portable `.exe` | Semua integrasi online OAuth2 (token DPAPI), telemetry real-time, macro builder, dan build portable auto-start siap pakai harian |

---

## 9. Lampiran: Matriks Lengkap 70 Keputusan (`/grill-me`)

<details>
<summary>Klik untuk membuka daftar lengkap Q1–Q70</summary>

| # | Area | Keputusan Terkunci |
| :--- | :--- | :--- |
| Q1 | Runtime & UI | Tauri (Rust + WebView2 UI) + Python sidecar ringan |
| Q2 | Budget Standby | Hot standby 200–400 MB RAM demi respon 0 detik (STT warm) |
| Q3 | Topologi Proses | Modular multi-service (daemon inti + worker terpisah per skill) |
| Q4 | Startup & Distribusi | Auto-start Windows di System Tray + build portable folder/`.exe` |
| Q5 | Storage Lokal | Hybrid: SQLite + FTS5 + folder Vault biasa |
| Q6 | Konfigurasi | Full lewat GUI Settings di dalam UI Jarvis |
| Q7 | Offline vs Online | Strict Offline-First; internet hanya saat butuh web/Google/Spotify |
| Q8 | Bahasa Perintah | Campuran santai Indonesia + Inggris (code-switching) |
| Q9 | Izin Aksi | Tiered Safety (aman instan, berisiko konfirmasi) |
| Q10 | Backup & Sync | Lokal di laptop saja tanpa fitur sync khusus |
| Q11 | Clap Engine | Hybrid DSP gate + profil spektral/MFCC lokal (1–4 kHz) |
| Q12 | Training Flow | Wizard visual GUI: 3s noise → 8x tepuk 2x → live match test |
| Q13 | False Positive Guard | Jendela 150–650 ms, cooldown 1.5s, WASAPI loopback suppression |
| Q14 | Trigger Cadangan | `Ctrl+Alt+Space` + klik System Tray + opsi mini pill |
| Q15 | Mic Handling | Ikuti Default Mic Windows + hot-plug aman |
| Q16 | Tepuk Saat Terbuka | Potong/re-trigger mode dengar baru (interupsi TTS) |
| Q17 | Indikator Privasi | Cukup System Tray saja (Hijau/Cyan/Abu) |
| Q18 | Fullscreen / Game | Tetap aktif penuh di atas semua jendela |
| Q19 | Multi-Monitor | Muncul di monitor tempat kursor berada (DPI-aware) |
| Q20 | Sensitivitas Ruangan | Otomatis adaptif mengikuti noise floor ruangan |
| Q21 | STT Engine | Faster-Whisper `base`/`small` CTranslate2 INT8 warm di RAM |
| Q22 | Akselerasi STT | Hot-load CPU INT8 (atau CUDA/DirectML jika ada GPU) |
| Q23 | VAD Engine | Silero VAD (ONNX ~2 MB) + fallback RMS |
| Q24 | UX Timer Hening | Countdown ring 2.0s→0s; lanjut bicara reset; Enter kirim, Esc batal |
| Q25 | Preview Live | Teks interim samar saat bicara + teks final terkunci |
| Q26 | Noise/Salah Bangun | Filter durasi ≥0.4s + no-speech prob → diam & kembali standby |
| Q27 | SFX & TTS | Efek sci-fi subtle + TTS offline Piper/SAPI (bisa di-Mute) |
| Q28 | Stay-Open | Full Stay-Open sampai ucap `"tutup/tidur/selesai/diam"` / close |
| Q29 | Chained Commands | Didukung penuh (`terus`, `lalu`, `kemudian`, `sama`, `dan`) |
| Q30 | Hybrid Input | Input bar selalu menerima suara & ketikan langsung |
| Q31 | Parser Pipeline | 3 lapis: Regex/Rule → `rapidfuzz` → TF-IDF + Logistic Regression |
| Q32 | Slot Extraction | Extractor ID/EN (waktu natural, URL, path, app, teks, urutan) |
| Q33 | Context Memory | Stack 10 item terakhir (`ini/itu/yang tadi/barusan`) |
| Q34 | Perintah Ambigu | 3 suggestion chips + skor confidence (klik / ucap 1–3) |
| Q35 | Slot Filling | Multi-turn ringan menanyakan slot yang hilang |
| Q36 | Macro / Routine | Macro Builder di GUI Settings |
| Q37 | Undo & Log | Searchable action log + Undo 1 klik / `"batalin tadi"` |
| Q38 | Konfirmasi | Countdown 3s (risiko sedang); wajib klik/`ya` (destruktif & auto-type >100 char) |
| Q39 | Error Recovery | Self-diagnostic toast + Coba Lagi / Settings / Copy Error |
| Q40 | Ekstensibilitas | Modular registry + folder drop-in `skills/` (manifest JSON) |
| Q41 | Estetika UI | True Iron Man Holo (grid, arc ring, chamfer/hex, cyan-blue glow) |
| Q42 | Standby UI | 100% tersembunyi di System Tray |
| Q43 | Layout Active HUD | Full floating Command Deck lebar di tengah layar |
| Q44 | Kartu File/Hasil | Draggable, thumbnail, badge, quick action bar lengkap |
| Q45 | Seleksi & Transfer | Badge `[1][2][3]` suara + panah/Enter + klik + drag-and-drop keluar |
| Q46 | Focus Stealing | Selalu ambil fokus keyboard saat HUD muncul |
| Q47 | Motion & Visualizer | Waveform/Arc FFT 60fps real-time + spring halus (GPU-light saat diam) |
| Q48 | Telemetry Strip | Lengkap: GPU, suhu/baterai, net up/down, & background workers aktif |
| Q49 | Card Pinning | Detach kartu jadi semi-transparent sticky widget di desktop |
| Q50 | Notifikasi Reminder | Custom Jarvis toast (Snooze 5m/15m/1j, Selesai, Buka, Chime) |
| Q51 | Reminders Engine | Daemon + SQLite tahan reboot/sleep + recurring + missed alerts |
| Q52 | Notes Engine | Markdown asli di `Vault/notes/` + FTS5 + auto-judul/`#tag` |
| Q53 | Clipboard Engine | Watcher real-time max 500, dedupe, pin, skip sensitif |
| Q54 | Screenshot Modes | Full screen & Drag region saja |
| Q55 | File Vault Search | Dual index: `Vault/` + folder read-only (Downloads/Docs/Desktop) + Everything CLI opsional |
| Q56 | Tanya File (0-LLM) | Metadata, preview, regex search, TF-IDF keywords, konversi/aksi |
| Q57 | Word Generator | `python-docx` + 4 template (Rapat, Laporan, Surat, Tabel) |
| Q58 | Auto-Type | Simulasi ketikan huruf demi huruf (`SendInput`), speed diatur, `Esc` stop |
| Q59 | OCR Engine | `Windows.Media.Ocr` bawaan OS (0 MB download) |
| Q60 | QR Scanner | `zxing-cpp` layar/area/clipboard + Copy, Open (link warning), Save |
| Q61 | Cek Status Web | HTTP, latency, redirect, DNS/IP, SSL expiry + pantau berkala |
| Q62 | Fetch Website | `httpx` + `trafilatura`/`selectolax` → MD/CSV/JSON/Word |
| Q63 | Baca Google | Zero AI API via DuckDuckGo/SearXNG/HTML parser atau GCSE → 5 kartu |
| Q64 | Google Calendar | OAuth2 penuh (baca/buat/ubah/hapus event) |
| Q65 | Google Docs | OAuth2 penuh (baca/append/buat doc) |
| Q66 | Spotify | Web API OAuth2 penuh sejak awal (cari & langsung putar) |
| Q67 | YouTube | `yt-dlp` (0 API key) → kartu `[1][2][3]` browser / audio background |
| Q68 | Analisa Ringan | CSV/Excel stats & mini-chart, teks stats, JSON formatter, diff, hash |
| Q69 | Kontrol Windows | Full: app index, volume, brightness, lock/sleep, Wi-Fi/BT, timer, kill hang |
| Q70 | Roadmap | 4 fase bertahap (Core+Clap → STT+Parser → Productivity → Web/OAuth/Macro) |

</details>
