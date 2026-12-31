"""Deterministic builder for JARVIS Zero v3.0 Super-NLU dataset (69 intents, 2,400+ ID/EN/Jaksel utterances).

Run from repo root:
    python scripts/build_nlu_dataset.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATASET_PATH = ROOT / "workers" / "stt_parser" / "intents_dataset.json"

# New v3.0 intents (appended cleanly to existing 57 intents)
NEW_INTENTS: list[dict] = [
    {
        "intent": "web_open",
        "label": "Buka Website / Layanan Web",
        "example_command": "buka google",
        "required_slots": [],
        "examples": [
            "buka google", "buka youtube", "buka github", "buka gmail", "buka maps",
            "buka notion", "buka figma", "buka canva", "buka instagram", "buka tiktok",
            "buka twitter", "buka reddit", "buka linkedin", "buka netflix", "buka tokopedia",
            "buka shopee", "buka wikipedia", "buka google translate", "buka spotify di chrome",
            "buka youtube di chrome", "buka google di edge", "buka web spotify", "buka situs github",
            "buka website google.com", "buka https://github.com", "buka whatsapp web",
            "open google", "open youtube", "open github", "open spotify in chrome",
            "launch gmail", "open netflix", "buka gugel", "buka yutub", "buka web spotify di chrome",
            "tolong buka google dong", "buka browser ke youtube", "kunjungi github.com",
            "buka halaman notion", "open reddit.com",
        ],
    },
    {
        "intent": "timer_status",
        "label": "Cek Sisa Waktu Timer",
        "example_command": "timer nya sisa berapa",
        "required_slots": [],
        "examples": [
            "timer nya sisa berapa", "sisa waktu timer berapa", "cek timer", "status timer",
            "timer masih berapa menit", "timer tinggal berapa lama", "lihat timer aktif",
            "ada timer yang jalan", "daftar timer", "how much time left on timer",
            "check timer", "timer status", "time remaining on timer", "remaining timer",
            "cek sisa timer", "berapa lama lagi timernya", "timer udah selesai belum",
            "lihat semua timer", "timer sekarang sisa berapa", "show active timers",
            "list timers", "timernya tinggal berapa", "cek hitung mundur",
            "sisa hitung mundur berapa", "check countdown", "berapa menit lagi timer",
        ],
    },
    {
        "intent": "timer_cancel",
        "label": "Batalkan Timer",
        "example_command": "batalkan timer",
        "required_slots": [],
        "examples": [
            "batalkan timer", "cancel timer", "stop timer", "hentikan timer", "matikan timer",
            "hapus timer", "clear timer", "reset timer", "batalin timer", "matiin timer",
            "stop all timers", "batalkan semua timer", "hapus semua timer", "tutup timer",
            "stop countdown", "hentikan hitung mundur", "batalkan hitung mundur",
            "matikan alarm timer", "timer stop", "stop timernya dong",
        ],
    },
    {
        "intent": "focus_pause",
        "label": "Jeda / Lanjut Mode Fokus",
        "example_command": "jeda pomodoro",
        "required_slots": [],
        "examples": [
            "jeda pomodoro", "pause pomodoro", "pause focus timer", "jeda fokus",
            "lanjutkan pomodoro", "resume focus timer", "toggle focus", "toggle_focus",
            "istirahat sebentar pomodoro", "pause sesi fokus", "jeda timer fokus",
            "resume pomodoro", "lanjutin fokus", "pause focus", "lanjut fokus",
            "tahan timer fokus", "freeze pomodoro", "jeda mode fokus",
        ],
    },
    {
        "intent": "focus_stop",
        "label": "Hentikan Mode Fokus",
        "example_command": "stop pomodoro",
        "required_slots": [],
        "examples": [
            "stop pomodoro", "hentikan pomodoro", "matikan mode fokus", "stop mode fokus",
            "selesai fokus", "akhiri sesi fokus", "batalkan pomodoro", "stop focus timer",
            "end focus session", "cancel pomodoro", "keluar mode fokus", "tutup fokus",
            "berhenti fokus", "sudahi sesi fokus", "matikan fokus", "turn off focus mode",
        ],
    },
    {
        "intent": "focus_status",
        "label": "Status Mode Fokus / Pomodoro",
        "example_command": "cek pomodoro",
        "required_slots": [],
        "examples": [
            "cek pomodoro", "status pomodoro", "pomodoro sisa berapa", "sisa waktu fokus",
            "cek sesi fokus", "status mode fokus", "focus status", "check pomodoro",
            "how long left on focus", "pomodoro tinggal berapa menit", "lihat status fokus",
            "berapa lama lagi sesi fokus", "focus timer status", "check focus session",
            "cek sisa pomodoro", "masih mode fokus gak",
        ],
    },
    {
        "intent": "task_create",
        "label": "Tambah Tugas / To-Do",
        "example_command": "tambah tugas kirim laporan",
        "required_slots": ["task_title"],
        "examples": [
            "tambah tugas kirim laporan", "buat tugas baru belanja bulanan", "bikin todo kerjakan pr",
            "tambah task review pull request", "tambahkan ke daftar tugas bayar listrik",
            "catat tugas meeting jam 3", "add task finish presentation", "create todo buy coffee",
            "new task update documentation", "add to my todo list clean desk",
            "bikin tugas belajar rust", "buat task fix bug login", "masukkan tugas telepon ibu",
            "tambahin tugas kirim email klien", "tambah tugas prioritas tinggi deploy server",
            "create high priority task backup database", "bikin daftar tugas siapkan slide",
            "new todo reply messages", "tambah task olah raga sore", "buat todo baca buku",
            "add a task call john", "buat tugas", "tambah tugas", "add task",
        ],
    },
    {
        "intent": "task_list",
        "label": "Lihat Daftar Tugas",
        "example_command": "lihat daftar tugas",
        "required_slots": [],
        "examples": [
            "lihat daftar tugas", "daftar tugas", "cek tugas saya", "apa saja tugas hari ini",
            "list tasks", "show my todos", "lihat todo list", "tugas apa yang belum selesai",
            "cek todo", "tampilkan semua tugas", "show task list", "what are my tasks",
            "my todos", "ada tugas apa aja", "buka daftar tugas", "task list",
            "pending tasks", "tugas yang masih aktif", "lihat task", "check my to do list",
            "list all pending tasks", "list tugas", "cek daftar kerjaan", "kerjaan hari ini apa",
        ],
    },
    {
        "intent": "task_complete",
        "label": "Tandai Tugas Selesai",
        "example_command": "selesaikan tugas kirim laporan",
        "required_slots": [],
        "examples": [
            "selesaikan tugas kirim laporan", "tandai tugas selesai belanja", "tugas nomor 1 selesai",
            "done task 2", "complete task finish report", "mark task as done buy milk",
            "check off todo review pr", "sudah selesai tugas bayar listrik", "beresin tugas 3",
            "tutup tugas belajar rust", "finish task 1", "tandai selesai task 2",
            "tugas 1 beres", "complete todo 4", "mark todo 1 complete", "selesai task email",
            "udah kelar tugas presentasi", "tandai kelar tugas 2",
        ],
    },
    {
        "intent": "task_delete",
        "label": "Hapus Tugas",
        "example_command": "hapus tugas 1",
        "required_slots": [],
        "examples": [
            "hapus tugas 1", "hapus tugas belanja", "buang todo nomor 2", "delete task 1",
            "remove todo buy milk", "delete task review", "hilangkan tugas 3",
            "buang tugas lama", "cancel task 2", "remove task 3", "hapus task 4",
            "del task 1", "delete my todo 2", "buang daftar tugas ini",
        ],
    },
    {
        "intent": "unit_convert",
        "label": "Konversi Satuan",
        "example_command": "konversi 10 km ke mil",
        "required_slots": [],
        "examples": [
            "konversi 10 km ke mil", "konversi 5 kg ke g", "ubah 30 celsius ke fahrenheit",
            "convert 100 cm to m", "convert 500 mb to gb", "10 km berapa mil",
            "30 c ke f", "2 jam berapa detik", "5000 g ke kg", "1 gb berapa mb",
            "ubah 100 f ke c", "konversi 20 ft ke m", "berapa meter 5 km", "convert 10 lb to kg",
            "3 km ke meter", "60 menit ke jam", "konversi suhu 25 c ke k", "2 tb ke gb",
            "convert 1500 ml to l", "100 cm ke in",
        ],
    },
    {
        "intent": "greeting_smalltalk",
        "label": "Sapaan & Obrolan Ringan",
        "example_command": "halo jarvis",
        "required_slots": [],
        "examples": [
            "halo", "halo jarvis", "hai", "hai jarvis", "hello", "hi", "hey",
            "selamat pagi", "selamat siang", "selamat sore", "selamat malam",
            "pagi jarvis", "malam jarvis", "good morning", "good afternoon", "good evening",
            "apa kabar", "gimana kabarnya", "how are you", "terima kasih", "makasih",
            "makasih ya", "makasih jarvis", "thanks", "thank you", "oke makasih",
            "siapa kamu", "who are you", "keren banget", "mantap jarvis",
        ],
    },
    {
        "intent": "weather_check",
        "label": "Cek Cuaca & Suhu",
        "example_command": "cek cuaca jakarta",
        "required_slots": [],
        "examples": [
            "cek cuaca", "suhu saat ini", "cuaca hari ini", "cuaca jakarta", "cuaca bandung",
            "cuaca surabaya", "apakah hari ini hujan", "gimana cuaca sekarang", "ramalan cuaca",
            "cek suhu udara", "suhu sekarang berapa", "weather today", "check weather",
            "what is the temperature", "current temperature", "weather in jakarta",
            "weather forecast", "cuaca di luar", "panas gak hari ini", "info cuaca",
        ],
    },
    {
        "intent": "stopwatch_start",
        "label": "Mulai Stopwatch",
        "example_command": "mulai stopwatch",
        "required_slots": [],
        "examples": [
            "mulai stopwatch", "start stopwatch", "hidupkan stopwatch", "jalankan stopwatch",
            "bikin stopwatch", "nyalakan stopwatch", "nyalain stopwatch", "start a stopwatch",
            "stopwatch mulai", "hitung waktu maju", "aktifkan stopwatch", "begin stopwatch",
        ],
    },
    {
        "intent": "stopwatch_stop",
        "label": "Hentikan Stopwatch",
        "example_command": "stop stopwatch",
        "required_slots": [],
        "examples": [
            "stop stopwatch", "hentikan stopwatch", "matikan stopwatch", "berhenti stopwatch",
            "selesai stopwatch", "akhiri stopwatch", "pause stopwatch", "freeze stopwatch",
            "stopwatch stop", "matiin stopwatch", "hentikan waktu stopwatch",
        ],
    },
    {
        "intent": "stopwatch_status",
        "label": "Cek Status Stopwatch",
        "example_command": "cek stopwatch",
        "required_slots": [],
        "examples": [
            "cek stopwatch", "status stopwatch", "stopwatch berapa lama", "waktu stopwatch",
            "lihat stopwatch", "check stopwatch", "stopwatch status", "elapsed stopwatch time",
            "stopwatch udah jalan berapa lama", "berapa detik stopwatch", "tampilkan stopwatch",
        ],
    },
    {
        "intent": "password_gen",
        "label": "Buat Password Kuat",
        "example_command": "buat password kuat",
        "required_slots": [],
        "examples": [
            "buat password kuat", "generate password", "bikin kata sandi", "buat password 16 karakter",
            "buat passphrase", "random password", "generate strong password", "bikin password acak",
            "generate password 20 characters", "buat sandi aman", "buatkan password baru",
            "create passphrase", "bikin passphrase 4 kata", "password generator", "kata sandi acak",
        ],
    },
    {
        "intent": "folder_open",
        "label": "Buka Folder Sistem",
        "example_command": "buka folder downloads",
        "required_slots": [],
        "examples": [
            "buka folder downloads", "buka folder unduhan", "buka folder dokumen",
            "buka folder documents", "buka folder desktop", "buka folder pictures",
            "buka folder gambar", "buka folder video", "buka folder musik",
            "buka folder vault", "open downloads folder", "open documents folder",
            "open desktop folder", "open pictures folder", "open vault folder",
            "tampilkan folder downloads", "masuk folder dokumen", "buka downloads",
            "buka dokumen", "buka pictures", "buka desktop",
        ],
    },
]

# Extra colloquial Indonesian, English, Jaksel & Whisper-typo expansions per intent
PREFIXES = ["", "tolong ", "bisa ", "coba ", "hey jarvis ", "eh "]
SUFFIXES = ["", " dong", " ya", " please"]


def expand_intent_examples(intent: str, base: list[str], target_min: int = 34) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []

    def add(s: str) -> None:
        clean = " ".join(s.strip().split())
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            out.append(clean)

    for b in base:
        add(b)

    # Intent-specific high-value paraphrases
    extras: dict[str, list[str]] = {
        "app_open": [
            "bukain chrome", "bukain vscode", "jalanin notepad", "nyalain spotify",
            "buka aplikasi spotify", "buka app chrome", "buka app vscode", "open app edge",
            "launch vs code", "buka google chrome sekarang", "buka firefox", "buka cursor",
            "buka file explorer", "buka kalkulator", "buka powershell", "buka cmd",
            "buka terminal", "buka excel", "buka powerpoint", "buka word", "buka task manager",
            "buka krome", "buka noteped", "buka spotifi", "buka discord", "buka telegram",
            "start chrome", "start edge", "open explorer", "open calculator", "buka paint",
        ],
        "app_close": [
            "tutupin chrome", "matiin spotify", "matikan discord", "hentikan chrome",
            "close edge", "quit firefox", "tutup cursor", "tutup excel", "tutup word",
            "tutup terminal", "tutup kalkulator", "close vscode", "matiin aplikasi chrome",
            "kill chrome", "tutup jendela chrome", "tutup notepad sekarang", "close spotify",
        ],
        "win_volume": [
            "kecilin dikit", "kecilin suara", "gedein suara", "kencengin volume",
            "naikin volume sedikit", "turunin volume 20 persen", "atur volume ke 40",
            "set volume 80", "volume 25", "volume 50 persen", "volume 100", "volume 0",
            "bisuin laptop", "senyapin suara", "nyalain suara", "unmute", "mute audio",
            "make it louder", "make it quieter", "turn volume down", "turn volume up",
            "lower volume by 15", "raise volume by 10", "suaranya kebesaran", "suaranya kekecilan",
            "folum 50", "turunin folum", "naikin folum",
        ],
        "win_brightness": [
            "redupin layar dikit", "gelapin layar", "terangin layar", "cerahin layar",
            "naikin brightness", "turunin brightness", "set brightness to 30", "brightness 80",
            "kecerahan 40 persen", "kecerahan maksimal", "layar terlalu terang", "layar terlalu gelap",
            "dim the screen", "brighten the screen", "screen brightness 60", "braitnes 50",
        ],
        "timer_set": [
            "buatkan alaram untuk 5 menit", "setel alarm untuk 5 menit", "setel alarm 10 menit",
            "alarm 5 menit", "pasang alaram 3 menit", "timer 10 menit", "10 menit timer",
            "hitung mundur 2 menit", "timer 45 detik", "timer setengah jam", "set timer 15 menit",
            "buat timer 20 menit", "pasang timer 1 jam", "countdown 60 seconds",
            "start 5 minute timer", "set a 3 minute timer", "timer 2 jam", "timer 1 menit 30 detik",
            "pasang timer buat masak 12 menit", "bikin timer 5 mnt", "timer 30 dtk",
            "set timer for 25 minutes", "start countdown 10 mins", "pasang alarm 15 menit lagi",
        ],
        "focus_start": [
            "mulai mode fokus 25 menit", "mulai pomodoro 45 menit", "start focus 30 minutes",
            "mode fokus", "pomodoro", "nyalain mode fokus", "fokus 50 menit", "mulai fokus",
            "pomodorro 25 menit", "session fokus baru", "mulai sesi belajar fokus",
            "aktifkan fokus shield", "start deep work timer", "bantu aku fokus 1 jam",
        ],
        "time_now": [
            "jam brp skrg", "sekarang pukul berapa", "hari ini hari apa", "tgl berapa hari ini",
            "tanggal berapa skrg", "cek jam", "cek tanggal", "waktu sekarang", "jam berapa ya",
            "tell me the time", "what time is it right now", "today's date", "what day is it today",
        ],
        "sys_info": [
            "cek batre", "baterai tinggal berapa", "status batre", "cek ram laptop",
            "penggunaan cpu", "pemakaian memori", "laptop lemot cek cpu", "battery percentage",
            "check cpu usage", "check memory", "how much ram used", "pc status", "system health",
        ],
        "calc_eval": [
            "hitung 15 + 27", "hitung 25 kali 48", "berapa 100 dibagi 4", "12 * 12 berapa",
            "hitung 50000 - 12500", "250 ditambah 750", "berapa hasil 8 kali 9",
            "what is 25 times 48", "calculate 100 / 5", "10 + 20 * 3", "akar 144",
            "hitung 15 persen dari 200000", "itungin 35 kali 6", "berapa 1000 bagi 8",
        ],
        "note_create": [
            "catat ide konten baru", "bikin catatan rapat senin", "tulis note beli beras",
            "simpan catatan password wifi kantor", "catat ini penting besok presentasi",
            "create note project roadmap", "take note call supplier", "write down meeting summary",
            "catetin belanjaan susu dan telur", "buat note harian", "bikin catatan baru",
        ],
        "reminder_create": [
            "ingetin aku besok jam 8 pagi", "ingatkan minum obat jam 9 malam",
            "ingatkan meeting 30 menit lagi", "remind me tomorrow at 3pm",
            "pasang pengingat bayar tagihan tanggal 25", "buat pengingat telepon dokter besok",
            "set alarm jam 6 pagi", "ingetin aku tiap jam minum air", "remind me in 2 hours",
            "pengingat baru rapatkan tim besok", "ingatkan olahraga sore ini jam 5",
        ],
        "vault_search": [
            "cari file pdf laporan", "cari dokumen skripsi", "temukan file excel gaji",
            "find file invoice", "search my files for budget", "locate presentation slides",
            "cari berkas kontrak", "dimana file tugas akhir", "cari file di downloads",
            "cari file terbaru di desktop", "everything cari laporan.pdf", "ext:pdf laporan",
        ],
        "web_search": [
            "cari di web harga laptop terbaru", "cari di google cuaca jakarta",
            "googling cara install docker", "search web python tutorial",
            "carikan info suhu saat ini", "cari di web berita hari ini",
            "google search best keyboard", "find on web how to bake bread",
            "search online rust async guide", "cari di internet resep nasi goreng",
        ],
        "screenshot_full": [
            "ss layar", "ambil ss", "skrinshot layar", "capture layar", "jepret layar",
            "tolong screenshot", "take screenshot now", "save screenshot", "ss full screen",
        ],
        "screenshot_region": [
            "ss area", "screenshot sebagian", "tangkap area layar", "capture region",
            "crop screenshot", "snip layar", "skrinshot kotak", "ss bagian layar",
        ],
        "routine_run": [
            "aktifkan mode kerja", "mode kerja", "mode belajar", "mode presentasi",
            "mode istirahat", "mode santai", "mode ngoding", "jalankan routine pagi",
            "mulai routine malam", "start work mode", "run study routine",
        ],
    }

    for ex in extras.get(intent, []):
        add(ex)

    # Fill to target_min using safe bilingual prefixes/suffixes on clean examples
    snapshot = list(out)
    for pref in PREFIXES[1:]:
        if len(out) >= target_min:
            break
        for ex in snapshot:
            if len(out) >= target_min:
                break
            low = ex.lower()
            if not low.startswith(("tolong", "bisa", "coba", "hey", "eh", "can ", "please ")):
                add(pref + ex)

    for suf in SUFFIXES[1:]:
        if len(out) >= target_min:
            break
        for ex in snapshot:
            if len(out) >= target_min:
                break
            low = ex.lower()
            if not low.endswith(("dong", "ya", "please")) and len(ex.split()) <= 5:
                add(ex + suf)

    return out


def main() -> None:
    raw = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    by_intent: dict[str, dict] = {}
    ordered_keys: list[str] = []

    for entry in raw.get("intents", []):
        k = str(entry["intent"])
        by_intent[k] = dict(entry)
        ordered_keys.append(k)

    for entry in NEW_INTENTS:
        k = str(entry["intent"])
        if k in by_intent:
            existing = list(by_intent[k].get("examples", []))
            for ex in entry["examples"]:
                if ex not in existing:
                    existing.append(ex)
            by_intent[k]["examples"] = existing
        else:
            by_intent[k] = dict(entry)
            ordered_keys.append(k)

    final_intents = []
    total_examples = 0
    for k in ordered_keys:
        item = by_intent[k]
        item["examples"] = expand_intent_examples(k, list(item.get("examples", [])), target_min=44)
        total_examples += len(item["examples"])
        final_intents.append(item)

    payload = {
        "version": "4.0.0",
        "intents": final_intents,
    }
    DATASET_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {len(final_intents)} intents, {total_examples} unique examples -> {DATASET_PATH}")


if __name__ == "__main__":
    main()
