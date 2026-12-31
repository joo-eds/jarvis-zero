"""3-Layer Zero-LLM Bilingual ID/EN Intent Parser (<5 ms inference, <50 ms fit)."""

from __future__ import annotations

import heapq
import importlib.util
import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from workers.common.rpc import log_stderr
from workers.stt_parser.normalizer import normalize_colloquial, phonetic_fold, repair_whisper_text
from workers.stt_parser.semantic_nlu import CorrectionMemory, OnnxSemanticMatcher, detect_math_expression
from workers.stt_parser.slots import SlotExtractor
from workers.stt_parser.tool_registry import UnifiedToolRegistry

DATASET_PATH = Path(__file__).resolve().parent / "intents_dataset.json"
DISAMBIGUATE_THRESHOLD = 0.65
FUZZY_THRESHOLD = 78.0
_HAS_SKLEARN = importlib.util.find_spec("sklearn") is not None
_HAS_RAPIDFUZZ = importlib.util.find_spec("rapidfuzz") is not None


@dataclass(frozen=True)
class IntentCandidate:
    intent: str
    label: str
    confidence: float
    example_command: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "label": self.label,
            "confidence": round(float(self.confidence), 4),
            "example_command": self.example_command,
        }


@dataclass(frozen=True)
class ParseResult:
    intent: str
    label: str
    confidence: float
    layer: str
    slots: dict[str, Any]
    missing_slots: list[str]
    slot_prompt: str | None
    disambiguate: bool
    top_3: list[dict[str, Any]] = field(default_factory=list)
    raw_text: str = ""
    latency_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.intent,
            "label": self.label,
            "confidence": round(float(self.confidence), 4),
            "layer": self.layer,
            "slots": self.slots,
            "missing_slots": self.missing_slots,
            "slot_prompt": self.slot_prompt,
            "disambiguate": self.disambiguate,
            "top_3": self.top_3,
            "raw_text": self.raw_text,
            "latency_ms": round(float(self.latency_ms), 3),
        }


def _normalize_text(text: str) -> str:
    cleaned = re.sub(r"[^\w\s#/:-]", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _damerau_levenshtein_ratio(a: str, b: str) -> float:
    """Normalized Damerau-Levenshtein similarity in [0.0, 100.0]."""
    if a == b:
        return 100.0
    la, lb = len(a), len(b)
    if la == 0 or lb == 0:
        return 0.0
    if abs(la - lb) > max(la, lb) * 0.45:
        return 0.0

    # Optimal string alignment (fast pure-Python DP)
    prev2 = list(range(lb + 1))
    prev1 = list(range(lb + 1))
    for i in range(1, la + 1):
        curr = [i] + [0] * lb
        ai = a[i - 1]
        for j in range(1, lb + 1):
            cost = 0 if ai == b[j - 1] else 1
            val = min(prev1[j] + 1, curr[j - 1] + 1, prev1[j - 1] + cost)
            if i > 1 and j > 1 and ai == b[j - 2] and a[i - 2] == b[j - 1]:
                val = min(val, prev2[j - 2] + cost)
            curr[j] = val
        prev2, prev1 = prev1, curr

    dist = prev1[lb]
    return (1.0 - dist / float(max(la, lb))) * 100.0


def _token_sort_similarity(a: str, b: str) -> float:
    ta = " ".join(sorted(a.split()))
    tb = " ".join(sorted(b.split()))
    return _damerau_levenshtein_ratio(ta, tb)


class RegexRuleEngine:
    """Layer 1: Deterministic high-precision regex rules covering all Phase 1-7 intents."""

    def __init__(self) -> None:
        self._rules: list[tuple[re.Pattern[str], str, float]] = [
            # Phase 1 HUD control & Undo
            (re.compile(r"^(?:tutup(?:\s+jarvis)?|tidur|selesai|diam|dismiss|close\s+jarvis|go\s+to\s+sleep|hide\s+window|stop\s+listening)$", re.I), "dismiss", 0.99),
            (re.compile(r"^(?:undo(?:\s+last\s+action)?|batalin(?:\s+tadi)?|batalkan(?:\s+(?:aksi\s+terakhir|barusan))?|kembalikan\s+yang\s+tadi|balikin\s+tadi|urungkan|revert(?:\s+last\s+command)?)$", re.I), "undo", 0.99),

            # v2.0 Routine Creation from Natural Language (must precede app_open/focus_start)
            (re.compile(r"\b(?:(?:kalau|jika)\s+(?:aku|saya|gue)\s+bilang\s+.+(?:buka|atur|mulai|buat|volume|fokus)|buat\s+(?:routine|rutinitas)\s+.+(?:buka|atur|mulai|volume|fokus))\b", re.I), "routine_create", 0.98),
            (re.compile(r"\b(?:aktifkan|jalankan|mulai|run)\s+(?:mode|routine|rutinitas)\s+(?:kerja|belajar|presentasi|istirahat|santai|ngoding|pagi|malam)\b|^(?:mode\s+(?:kerja|belajar|presentasi|istirahat|santai|ngoding))$", re.I), "routine_run", 0.96),

            (re.compile(r"\b(?:pilih|buka|select|open|pick|choose)\s+(?:kartu|card|hasil|option|pilihan)?\s*(?:nomor|no\.?|number|yang)?\s*(?:1|2|3|4|5|satu|dua|tiga|empat|lima|pertama|kedua|ketiga|first|second|third)\b", re.I), "select_card", 0.96),
            (re.compile(r"\b(?:pin|sematkan|tempel|jadikan\s+sticky)\s+(?:kartu|card|hasil)?\s*(?:nomor|no\.?|number|yang)?\s*(?:1|2|3|4|5|satu|dua|tiga|empat|lima|pertama|kedua|ketiga|first|second|third)\b", re.I), "pin_card", 0.96),

            # v3.0 Smalltalk / greetings (exact/short only so real commands are never shadowed)
            (re.compile(r"^(?:halo|hai|hi|hey|hello|selamat\s+(?:pagi|siang|sore|malam)|(?:pagi|siang|sore|malam)\s+jarvis|good\s+(?:morning|afternoon|evening)|apa\s+kabar|gimana\s+kabar(?:nya)?|how\s+are\s+you|terima\s+kasih|makasih(?:\s+(?:ya|jarvis))?|thanks|thank\s+you|oke\s+makasih|siapa\s+kamu|who\s+are\s+you|mantap\s+jarvis|keren\s+banget)(?:\s+jarvis)?$", re.I), "greeting_smalltalk", 0.98),

            # v4.0 Weather, Stopwatch, Password Generator, Folder Open (before app_open!)
            (re.compile(r"\b(?:cek\s+cuaca|cuaca\s+(?:hari\s+ini|sekarang|di\s+\w+|\w+)|info\s+cuaca|ramalan\s+cuaca|suhu\s+(?:saat\s+ini|sekarang|udara)|apakah\s+hari\s+ini\s+hujan|panas\s+gak\s+hari\s+ini|weather(?:\s+(?:today|forecast|in\s+\w+))?|check\s+weather|current\s+temperature|what\s+is\s+the\s+temperature)\b", re.I), "weather_check", 0.97),
            (re.compile(r"\b(?:(?:stop|hentikan|matikan|matiin|berhenti|selesai|akhiri|pause|freeze)\s+stopwatch|stopwatch\s+stop)\b", re.I), "stopwatch_stop", 0.98),
            (re.compile(r"\b(?:(?:cek|status|lihat|tampilkan|check)\s+stopwatch|stopwatch\s+(?:status|berapa\s+lama|udah\s+jalan)|waktu\s+stopwatch|elapsed\s+stopwatch|berapa\s+detik\s+stopwatch)\b", re.I), "stopwatch_status", 0.98),
            (re.compile(r"\b(?:(?:mulai|start|hidupkan|jalankan|bikin|nyalakan|nyalain|aktifkan|begin)\s+(?:a\s+)?stopwatch|stopwatch\s+mulai|hitung\s+waktu\s+maju)\b", re.I), "stopwatch_start", 0.98),
            (re.compile(r"\b(?:(?:buat(?:kan)?|bikin|generate|create|random)\s+(?:strong\s+|new\s+)?(?:password|passphrase|kata\s+sandi|sandi\s+aman)|password\s+generator|kata\s+sandi\s+acak)\b", re.I), "password_gen", 0.97),
            (re.compile(r"\b(?:(?:buka|open|tampilkan|masuk)\s+(?:folder\s+)?(?:downloads?|unduhan|dokumen|documents?|desktop|pictures?|gambar|videos?|musik|music|vault)|open\s+(?:downloads?|documents?|desktop|pictures?|vault)\s+folder)\b", re.I), "folder_open", 0.98),

            # v3.0 Timers & relative alarms (BEFORE reminder_snooze & reminder_create!)
            (re.compile(r"\b(?:(?:sisa\s+(?:waktu\s+)?)?timer(?:\s+nya)?\s+(?:sisa|tinggal)\s+berapa|cek\s+(?:sisa\s+)?timer|status\s+timer|daftar\s+timer|lihat\s+timer(?:\s+aktif)?|show\s+active\s+timers?|list\s+timers?|check\s+timer|timer\s+status|time\s+(?:left|remaining)\s+on\s+timer|sisa\s+hitung\s+mundur|cek\s+hitung\s+mundur)\b", re.I), "timer_status", 0.98),
            (re.compile(r"\b(?:(?:batalkan|batalin|stop|hentikan|matikan|matiin|hapus|clear|reset|cancel)\s+(?:semua\s+|all\s+)?(?:timer|hitung\s+mundur|countdown)|timer\s+stop)\b", re.I), "timer_cancel", 0.98),
            (re.compile(r"\b(?:(?:set|pasang|buat|buatkan|bikin|mulai|start|setel)\s+(?:a\s+|an\s+)?(?:timer|alaram|alarm)(?:\s+(?:untuk|for|selama))?\s+(?:\d+|setengah)\s*(?:detik|dtk|sec|second|menit|mnt|min|jam|hr|hour)|hitung\s+mundur\s+\d+|(?:timer|alarm|alaram)\s+\d+\s*(?:detik|dtk|sec|menit|mnt|min|jam|hr)|^\d+\s*(?:menit|mnt|detik|dtk)\s+timer$)\b", re.I), "timer_set", 0.98),

            # v3.0 Focus / Pomodoro split (BEFORE spotify_control so pause/toggle focus never hits Spotify!)
            (re.compile(r"^(?:toggle_focus|toggle\s+focus)$|\b(?:(?:jeda|pause|resume|lanjutkan|lanjutin)\s+(?:pomodoro|focus(?:\s+timer)?|mode\s+fokus|sesi\s+fokus))\b", re.I), "focus_pause", 0.98),
            (re.compile(r"\b(?:(?:stop|hentikan|matikan|akhiri|batalkan|cancel|end|turn\s+off|sudahi)\s+(?:pomodoro|focus(?:\s+(?:mode|timer|session))?|mode\s+fokus|sesi\s+fokus))\b", re.I), "focus_stop", 0.98),
            (re.compile(r"\b(?:(?:cek|status|sisa|check)\s+(?:sisa\s+|waktu\s+|sesi\s+|mode\s+)?(?:pomodoro|fokus|focus)|(?:pomodoro|fokus)\s+(?:sisa|tinggal)\s+berapa)\b", re.I), "focus_status", 0.98),

            # v3.0 Tasks / To-Do CRUD
            (re.compile(r"\b(?:(?:selesaikan|tandai(?:\s+selesai)?|beresin|complete|finish|mark(?:\s+as\s+done)?|check\s+off)\s+(?:tugas|task|todo|to-do)|(?:tugas|task|todo)\s+\d+\s+(?:selesai|done|beres|kelar))\b", re.I), "task_complete", 0.97),
            (re.compile(r"\b(?:(?:hapus|buang|delete|remove|cancel|del)\s+(?:tugas|task|todo|to-do))\b", re.I), "task_delete", 0.97),
            (re.compile(r"\b(?:(?:lihat|cek|list|show|tampilkan|buka|check)\s+(?:semua\s+|my\s+|all\s+|daftar\s+)?(?:tugas|tasks?|todos?|to-?do(?:\s+list)?|kerjaan)|daftar\s+tugas|task\s+list|todo\s+list|what\s+are\s+my\s+tasks|ada\s+tugas\s+apa|pending\s+tasks)\b", re.I), "task_list", 0.97),
            (re.compile(r"\b(?:(?:tambah(?:kan|in)?|buat|bikin|catat|add|create|new)\s+(?:a\s+|ke\s+(?:daftar\s+)?)?(?:daftar\s+|high\s+priority\s+|low\s+priority\s+)?(?:tugas|task|todo|to-?do))\b", re.I), "task_create", 0.97),

            # v3.0 Web open & explicit "buka <site> di chrome" (BEFORE gdocs_read & app_open!)
            (re.compile(r"\b(?:buka|open|launch|kunjungi)\s+(?:web\s+|situs\s+|website\s+|halaman\s+)?(?:https?://\S+|(?:[a-z0-9-]+\.)+(?:com|org|net|io|dev|id|co\.id|so|app)(?:/\S*)?|(?:google|youtube|github|gmail|maps|notion|figma|canva|instagram|tiktok|twitter|reddit|linkedin|netflix|tokopedia|shopee|wikipedia|whatsapp\s+web|google\s+translate)(?:\s+(?:di|in|via|pakai)\s+(?:chrome|edge|firefox))?|(?:spotify|gugel|yutub)\s+(?:di|in|via|pakai)\s+(?:chrome|edge|firefox)|web\s+spotify)\b", re.I), "web_open", 0.98),

            # v3.0 Unit converter
            (re.compile(r"\b(?:konversi|convert|ubah)\s+-?\d+(?:[.,]\d+)?\s*(?:km|cm|mm|m|mi|mil|ft|in|kg|g|mg|lb|oz|tb|gb|mb|kb|b|c|celsius|f|fahrenheit|k|kelvin|h|jam|min|menit|s|detik)\s+(?:ke|to|jadi)\b|\b\d+(?:[.,]\d+)?\s*(?:km|kg|gb|mb|tb|cm|m|c|f|jam|menit)\s+berapa\s*(?:mil|mi|g|kg|mb|gb|m|cm|f|c|detik|jam)?\b", re.I), "unit_convert", 0.97),

            # v2.0 Core Everyday OS, Time, SysInfo, Timer, Window, Media, Volume, Brightness
            (re.compile(r"\b(?:jam\s+berapa|sekarang\s+jam|pukul\s+berapa|tanggal\s+berapa|hari\s+(?:ini\s+)?apa|what\s+time\s+is\s+it|what\s+date\s+is\s+(?:it|today)|current\s+time)\b", re.I), "time_now", 0.98),
            (re.compile(r"\b(?:cek\s+baterai|sisa\s+baterai|status\s+baterai|battery\s+status|check\s+battery|cek\s+(?:cpu|ram|memori)|status\s+(?:sistem|laptop|pc|komputer)|system\s+(?:status|info)|kondisi\s+laptop|info\s+pc)\b", re.I), "sys_info", 0.97),
            (re.compile(r"\b(?:(?:set|pasang|buat|mulai|start)\s+(?:a\s+)?timer|hitung\s+mundur|^timer\s+\d+)\b", re.I), "timer_set", 0.97),
            (re.compile(r"\b(?:(?:snap|geser|taruh|pindah)\s+jendela|maximize\s+jendela|perbesar\s+jendela|minimize\s+semua|tampilkan\s+desktop|bersihkan\s+layar\s+desktop|tutup\s+jendela\s+(?:ini|aktif)|close\s+active\s+window|snap\s+(?:left|right))\b", re.I), "win_window", 0.97),
            (re.compile(r"\b(?:pause|jeda|next\s+track|lagu\s+berikutnya|previous\s+song|lagu\s+sebelumnya|now\s+playing|volume\s+spotify|atur\s+volume\s+spotify|stop\s+lagu)\s+spotify\b|\bspotify\s+(?:pause|next|prev|volume)\b", re.I), "spotify_control", 0.98),
            (re.compile(r"\b(?:pause|jeda|lanjutkan|skip|next|prev|previous)\s+(?:musik|lagu|video|media|track|song)\b|\b(?:lagu\s+(?:selanjutnya|berikutnya|sebelumnya)|play\s+pause)\b", re.I), "win_media", 0.96),
            (re.compile(r"\b(?:(?:atur|set|naikkan|turunkan|mute|unmute)\s+volume|volume\s+\d+|volume\s+(?:up|down|naik|turun|sedikit|banyak)|bisuin\s+suara|senyapin)\b", re.I), "win_volume", 0.97),
            (re.compile(r"\b(?:(?:atur|set|naikkan|turunkan)\s+(?:kecerahan|brightness)|(?:kecerahan|brightness)\s+\d+|redup(?:in|kan)\s+layar|gelap(?:in|kan)\s+layar|terang(?:in|kan)\s+layar)\b", re.I), "win_brightness", 0.97),

            # Phase 3 Vision & Productivity
            (re.compile(r"\b(?:baca\s+(?:teks\s+(?:di|dari)\s+)?(?:layar|gambar|screenshot|[^\s]+\.(?:png|jpg|jpeg))|ekstrak\s+teks\s+dari|ocr\s+(?:layar|screen|this\s+region)|read\s+screen(?:\s+text)?|extract\s+text\s+from\s+(?:screen|screenshot))\b", re.I), "ocr_screen", 0.97),
            (re.compile(r"\b(?:scan\s+qr|pindai\s+(?:kode\s+)?qr|read\s+qr|decode\s+(?:qr|barcode)|generate\s+qr|buat\s+qr\s+code|baca\s+barcode)\b", re.I), "qr_scan", 0.97),
            (re.compile(r"\b(?:screenshot|ss|tangkap|capture)\s+(?:a\s+)?(?:screen\s+)?(?:area|region|sebagian|kotak|crop)\b|\bsnipping\s+screen\s+region\b", re.I), "screenshot_region", 0.97),
            (re.compile(r"^(?:screenshot|ss\s+layar|ambil\s+screenshot|tangkap\s+layar|take\s+a?\s*screenshot|capture\s+(?:full\s+)?screen|screen\s+capture|jepret\s+layar)\b", re.I), "screenshot_full", 0.97),

            # Notes
            (re.compile(r"\b(?:tambah(?:kan|in)?\s+(?:baris\s+)?(?:ke|to)\s+(?:catatan|note)|append\s+to\s+(?:the\s+last\s+)?note|lanjutkan\s+catatan)\b", re.I), "note_append", 0.96),
            (re.compile(r"\b(?:hapus|buang|delete|remove|trash)\s+(?:catatan|note)\b", re.I), "note_delete", 0.96),
            (re.compile(r"\b(?:cari|temukan|lihat\s+daftar|search|find|look\s+up)\s+(?:my\s+)?(?:catatan|notes?)\b", re.I), "note_search", 0.96),
            (re.compile(r"\b(?:catat|buat\s+catatan|bikin\s+note|tulis(?:kan)?\s+catatan|simpan\s+catatan|create\s+a?\s*note|take\s+a?\s*note|new\s+note|save\s+note|write\s+down(?:\s+this\s+note)?)\b", re.I), "note_create", 0.96),

            # Reminders (snooze before create so "remind me again later" matches snooze)
            (re.compile(r"\b(?:snooze|tunda|undurkan|geser)\s+(?:pengingat|reminder|alarm)\b|\bremind\s+me\s+again\s+later\b", re.I), "reminder_snooze", 0.97),
            (re.compile(r"\b(?:lihat|daftar|cek|list|show|upcoming)\s+(?:semua\s+|my\s+)?(?:pengingat|reminders?)\b|\bada\s+pengingat\s+apa\b", re.I), "reminder_list", 0.96),
            (re.compile(r"\b(?:ingatkan|ingetin|remind\s+me|(?:pasang|buat|bikin|set|create)\s+(?:pengingat|reminder|alarm))\b", re.I), "reminder_create", 0.96),

            # Clipboard
            (re.compile(r"\b(?:pin|sematkan|kunci|lock|keep)\s+(?:item\s+)?(?:clipboard|salinan)\b", re.I), "clipboard_pin", 0.96),
            (re.compile(r"\b(?:riwayat\s+clipboard|buka\s+clipboard|clipboard\s+(?:history|vault)|search\s+clipboard|list\s+recent\s+copied)\b", re.I), "clipboard_list", 0.96),

            # Google Docs & Calendar (before vault_search so "cari file di gdocs" / "cari dokumen di google drive" go to gdocs)
            (re.compile(r"\b(?:buat|bikin|create|append|tambah(?:kan)?|write|make)\s+(?:new\s+|a\s+)?(?:(?:text|paragraf)\s+(?:ke|to)\s+)?(?:google\s+docs?|gdocs?)\b", re.I), "gdocs_create", 0.96),
            (re.compile(r"\b(?:baca|cari|buka|lihat|read|search|open|fetch|tampilkan)\s+(?:isi\s+|file\s+|dokumen\s+)?(?:di\s+|from\s+)?(?:google\s+docs?|google\s+drive|gdocs?)\b", re.I), "gdocs_read", 0.96),
            (re.compile(r"\b(?:jadwalkan|schedule|book|update|tambah(?:kan)?|create|buat|bikin)\s+(?:event|acara|meeting|appointment|jadwal)?\s*(?:di|ke|on|to)?\s*(?:google\s+calendar|gcal|kalender)\b|\b(?:create|schedule)\s+(?:google\s+)?calendar\s+(?:event|meeting)\b", re.I), "gcal_create", 0.96),
            (re.compile(r"\b(?:cek|lihat|list|show|check|baca)\s+(?:jadwal\s+|events?\s+)?(?:di\s+|on\s+)?(?:google\s+calendar|gcal|kalender)\b|\bagenda\s+(?:rapat|minggu\s+ini)\b|\bwhat\s+is\s+on\s+my\s+schedule\b", re.I), "gcal_list", 0.95),

            # Vault, Ask File, DOCX, Auto-Type
            (re.compile(r"\b(?:buat|bikin|create|generate|make)\s+(?:dokumen\s+word|file\s+docx|word\s+document|docx|laporan\s+word|surat\s+resmi\s+docx)\b", re.I), "docx_generate", 0.96),
            (re.compile(r"\b(?:ketik(?:kan)?(?:\s+otomatis)?|autotype|auto\s+type|type\s+(?:this|the\s+last))\b", re.I), "autotype", 0.96),
            (re.compile(r"\b(?:analisis|ringkas|tanya|summarize|inspect|ask)\s+(?:isi\s+)?(?:file|dokumen|berkas|document)\b", re.I), "ask_file", 0.95),
            (re.compile(r"\b(?:cari|temukan|search|find|locate)\s+(?:my\s+)?(?:file|berkas|dokumen|vault\s+files)\b", re.I), "vault_search", 0.95),

            # Phase 5-7 Focus/Knowledge/DevTools (before spotify_control so "pause focus timer" hits focus_start)
            (re.compile(r"\b(?:focus\s+(?:mode|shield|timer)|mode\s+fokus|pomodoro)\b", re.I), "focus_start", 0.96),
            (re.compile(r"\b(?:tanya\s+(?:second\s+brain|knowledge\s+base)|ask\s+(?:my\s+)?(?:knowledge\s+base|second\s+brain)|what\s+do\s+my\s+notes\s+say)\b", re.I), "knowledge_ask", 0.96),
            (re.compile(r"\b(?:indeks\s+ulang\s+knowledge|reindex\s+vault\s+knowledge|knowledge\s+graph|find\s+duplicate\s+files|deteksi\s+file\s+duplikat)\b", re.I), "knowledge_search", 0.96),
            (re.compile(r"\b(?:workspace|ruang\s+kerja)\b", re.I), "workspace_restore", 0.95),
            (re.compile(r"\b(?:git\s+status|git\s+log|git\s+diff|branch\s+git)\b", re.I), "dev_git_status", 0.97),
            (re.compile(r"\b(?:port\s+aktif|listening\s+(?:tcp\s+)?ports?|list\s+open\s+ports|top\s+cpu\s+processes|tail\s+application\s+log)\b", re.I), "dev_ports", 0.96),
            (re.compile(r"\b(?:run|execute|jalankan|eksekusi)\s+(?:a\s+|local\s+)?(?:script|skrip)\b", re.I), "dev_run_script", 0.97),
            (re.compile(r"\b(?:jalankan\s+skill|run\s+skill|execute\s+plugin|installed\s+skills|daftar\s+skill|quick\s+calc)\b", re.I), "skill_run", 0.96),

            # Phase 4 Web, Spotify, YouTube, Analytics, Macros, Win Controls
            (re.compile(r"\b(?:cek|check|periksa)\s+(?:status\s+website|website\s+status|http\s+status|ssl|ping\s+website)\b", re.I), "web_status", 0.96),
            (re.compile(r"\b(?:monitor\s+website|web\s+monitors?|uptime\s+monitoring|pantau\s+(?:website|situs))\b", re.I), "web_monitor", 0.96),
            (re.compile(r"\b(?:ambil\s+isi\s+(?:halaman\s+)?web|ekstrak\s+artikel|scrape\s+tabel|fetch\s+webpage|extract\s+article\s+text|download\s+web\s+table)\b", re.I), "web_fetch", 0.95),
            (re.compile(r"\b(?:cari\s+di\s+(?:google|web)|web\s+search|google\s+search|search\s+the\s+web)\b", re.I), "web_search", 0.96),
            (re.compile(r"\b(?:pause|jeda|next\s+track|lagu\s+berikutnya|previous\s+song|lagu\s+sebelumnya|now\s+playing|volume\s+spotify|stop\s+lagu)\s*(?:spotify)?\b", re.I), "spotify_control", 0.96),
            (re.compile(r"\b(?:putar|mainkan|stel|play)\s+(?:lagu|musik|song|playlist|music)?\s*(?:.*?\s+)?(?:di\s+|on\s+)?spotify\b|\bplay\s+spotify\b", re.I), "spotify_play", 0.96),
            (re.compile(r"\b(?:cari\s+(?:video\s+)?(?:di\s+)?youtube|youtube\s+search|search\s+youtube|find\s+youtube\s+video)\b", re.I), "youtube_search", 0.96),
            (re.compile(r"\b(?:statistik\s+csv|csv\s+statistics|pretty\s+print\s+json|validasi\s+json|diff\s+two\s+texts|bandingkan\s+dua\s+teks|hash\s+sha256|file\s+checksum|word\s+count)\b", re.I), "analytics_stats", 0.95),
            (re.compile(r"\b(?:jalankan|execute|run|buat|create|list)\s+macro\b|\baktifkan\s+mode\s+(?:kerja|belajar)\b", re.I), "macro_run", 0.95),
            (re.compile(r"\b(?:tidurkan\s+(?:laptop|komputer|pc|windows)|sleep\s+(?:laptop|computer|pc|windows)|mode\s+tidur\s+windows|naikkan\s+volume|turunkan\s+volume|set\s+system\s+volume|lock\s+workstation|kunci\s+layar\s+windows)\b", re.I), "win_control", 0.96),

            # v2.0 App open/close (after specific views/folders/web/gdocs rules so they don't shadow)
            (re.compile(r"\b(?:buka|open|launch|start)\s+(?:aplikasi\s+|app\s+)?(?:chrome|google\s+chrome|edge|firefox|vscode|vs\s+code|cursor|notepad|explorer|file\s+explorer|terminal|powershell|cmd|spotify|whatsapp|discord|telegram|word|excel|powerpoint|kalkulator|calculator|calc|paint|task\s+manager)\b", re.I), "app_open", 0.96),
            (re.compile(r"\b(?:tutup|close|matikan|hentikan|quit)\s+(?:aplikasi\s+|app\s+)?(?:chrome|google\s+chrome|edge|firefox|vscode|vs\s+code|cursor|notepad|explorer|terminal|powershell|cmd|spotify|whatsapp|discord|telegram|word|excel|powerpoint|kalkulator|calculator|calc|paint)\b", re.I), "app_close", 0.96),

            (re.compile(r"^(?:bantuan|help|jarvis\s+bisa\s+apa\s+saja|what\s+can\s+you\s+do|list\s+commands|daftar\s+perintah\s+suara)$", re.I), "help", 0.98),
            (re.compile(r"\b(?:buka\s+(?:pengaturan|tab\s+workers|halaman\s+knowledge|halaman\s+automation|kalibrasi|perpustakaan|menu\s+otomasi|latih\s+tepukan)|open\s+settings|go\s+to\s+devtools|show\s+clap\s+trainer|switch\s+to\s+command\s+deck)\b", re.I), "open_view", 0.95),
        ]

    def match(self, text: str) -> tuple[str, float] | None:
        stripped = text.strip()
        if not stripped:
            return None
        for pattern, intent, conf in self._rules:
            if pattern.search(stripped):
                return intent, conf
        return None


class FuzzyMatcher:
    """Layer 2: rapidfuzz (C++ process.extract) if installed, else pure-Python token-sort + Damerau-Levenshtein."""

    def __init__(self, phrases: list[tuple[str, str]], threshold: float = FUZZY_THRESHOLD) -> None:
        self.threshold = float(threshold)
        self._entries: list[tuple[str, str, set[str], set[str]]] = []
        self._rf_phrases: list[str] = []
        self._rf_intents: list[str] = []
        for phrase, intent in phrases:
            norm = _normalize_text(phrase)
            if norm:
                toks = set(norm.split())
                bigrams = {norm[i : i + 2] for i in range(max(0, len(norm) - 1))}
                self._entries.append((norm, intent, toks, bigrams))
                self._rf_phrases.append(norm)
                self._rf_intents.append(intent)
        self._rf_fuzz: Any = None
        self._rf_process: Any = None
        if _HAS_RAPIDFUZZ:
            from rapidfuzz import fuzz as rf_fuzz  # type: ignore[import-not-found]
            from rapidfuzz import process as rf_process  # type: ignore[import-not-found]

            self._rf_fuzz = rf_fuzz
            self._rf_process = rf_process

    def match(self, text: str) -> list[tuple[str, float]]:
        norm = _normalize_text(text)
        if not norm:
            return []
        if self._rf_fuzz is not None and self._rf_process is not None:
            scores_by_intent: dict[str, float] = {}
            hits_sort = self._rf_process.extract(
                norm,
                self._rf_phrases,
                scorer=self._rf_fuzz.token_sort_ratio,
                limit=8,
                score_cutoff=self.threshold - 15.0,
            )
            for _phrase, score, idx in hits_sort:
                intent = self._rf_intents[idx]
                s = float(score)
                if s > scores_by_intent.get(intent, 0.0):
                    scores_by_intent[intent] = s
            # Only pay for token_set_ratio when token_sort_ratio didn't already clear the threshold
            if not scores_by_intent or max(scores_by_intent.values()) < self.threshold:
                q_len = len(norm)
                hits_set = self._rf_process.extract(
                    norm,
                    self._rf_phrases,
                    scorer=self._rf_fuzz.token_set_ratio,
                    limit=12,
                    score_cutoff=self.threshold - 5.0,
                )
                for phrase, score, idx in hits_set:
                    p_len = len(phrase)
                    if min(q_len, p_len) / max(1, max(q_len, p_len)) < 0.55:
                        continue
                    intent = self._rf_intents[idx]
                    s = float(score) * 0.94
                    if s > scores_by_intent.get(intent, 0.0):
                        scores_by_intent[intent] = s
            return sorted(scores_by_intent.items(), key=lambda kv: kv[1], reverse=True)

        # Fast pre-filter using character bigram Jaccard -> run Damerau-Levenshtein only on top-12 candidates
        q_bigrams = {norm[i : i + 2] for i in range(max(0, len(norm) - 1))}
        q_len = len(norm)
        pre_scored: list[tuple[float, str, str]] = []
        for phrase, intent, _, p_bigrams in self._entries:
            if abs(q_len - len(phrase)) > max(q_len, len(phrase)) * 0.45:
                continue
            inter = len(q_bigrams & p_bigrams)
            if inter == 0:
                continue
            union = len(q_bigrams | p_bigrams)
            jacc = inter / float(union) if union else 0.0
            if jacc >= 0.28:
                pre_scored.append((jacc, phrase, intent))

        pre_scored.sort(key=lambda item: item[0], reverse=True)
        scores_by_intent = {}
        for _, phrase, intent in pre_scored[:12]:
            s = _token_sort_similarity(norm, phrase)
            if s > scores_by_intent.get(intent, 0.0):
                scores_by_intent[intent] = s
        return sorted(scores_by_intent.items(), key=lambda kv: kv[1], reverse=True)


class TfIdfLogRegClassifier:
    """Layer 3: sklearn if installed, else pure-NumPy hybrid word (1-2) + char_wb (3-4) TF-IDF + LogReg."""

    def __init__(self, max_features: int = 2200) -> None:
        self.max_features = max_features
        self.classes: list[str] = []
        self.vocab: dict[str, int] = {}
        self.idf: np.ndarray = np.zeros(0, dtype=np.float32)
        self.weights: np.ndarray = np.zeros((0, 0), dtype=np.float32)
        self.bias: np.ndarray = np.zeros(0, dtype=np.float32)
        self._sklearn_pipe: Any = None
        self.fit_ms: float = 0.0
        self.backend_name: str = "numpy_tfidf_logreg"

    @staticmethod
    def _extract_ngrams(text: str) -> set[str]:
        words = text.lower().split()
        if not words:
            return set()
        feats = set(words)
        nw = len(words)
        if nw > 1:
            feats.update(f"{words[i]}_{words[i + 1]}" for i in range(nw - 1))
        for w in words:
            padded = f"<{w}>"
            wl = len(padded)
            if wl >= 4:
                feats.update("c3:" + padded[i : i + 3] for i in range(wl - 2))
            if wl >= 5 and len(w) <= 18:
                feats.update("c4:" + padded[i : i + 4] for i in range(wl - 3))
        return feats

    def fit(self, samples: list[tuple[str, str]]) -> float:
        t0 = time.perf_counter()
        texts = [t for t, _ in samples]
        labels = [lbl for _, lbl in samples]
        self.classes = sorted(set(labels))
        class_to_idx = {c: i for i, c in enumerate(self.classes)}

        if _HAS_SKLEARN:
            from sklearn.feature_extraction.text import TfidfVectorizer  # type: ignore[import-not-found]
            from sklearn.linear_model import LogisticRegression  # type: ignore[import-not-found]
            from sklearn.pipeline import Pipeline  # type: ignore[import-not-found]

            pipe = Pipeline(
                [
                    ("tfidf", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)),
                    ("clf", LogisticRegression(C=6.0, max_iter=300, random_state=42)),
                ]
            )
            pipe.fit(texts, labels)
            self._sklearn_pipe = pipe
            self.classes = list(pipe.classes_)
            self.backend_name = "sklearn_tfidf_logreg"
            self.fit_ms = (time.perf_counter() - t0) * 1000.0
            return self.fit_ms

        self._sklearn_pipe = None
        self.backend_name = "numpy_tfidf_logreg"

        # Pure-NumPy deterministic TF-IDF + Centroid-Initialized Sign-Scaled Softmax Logistic Regression
        doc_feats: list[set[str]] = []
        df_counts: dict[str, int] = {}
        df_get = df_counts.get
        for t in texts:
            s = self._extract_ngrams(t)
            doc_feats.append(s)
            for g in s:
                df_counts[g] = df_get(g, 0) + 1

        top_feats = heapq.nlargest(
            self.max_features,
            ((cnt, g) for g, cnt in df_counts.items() if cnt >= 2),
        )
        self.vocab = {g: idx for idx, (_, g) in enumerate(top_feats)}
        n_docs = len(texts)
        n_feats = len(self.vocab)
        n_classes = len(self.classes)

        df_arr = np.array([cnt for cnt, _ in top_feats], dtype=np.float32)
        self.idf = (np.log((1.0 + n_docs) / (1.0 + df_arr)) + 1.0).astype(np.float32)

        X = np.zeros((n_docs, n_feats), dtype=np.float32)
        vget = self.vocab.get
        for row_idx, feats in enumerate(doc_feats):
            cols = [c for c in map(vget, feats) if c is not None]
            if cols:
                X[row_idx, cols] = 1.0
        X *= self.idf
        norms = np.sqrt(np.einsum("ij,ij->i", X, X))[:, None]
        norms[norms == 0] = 1.0
        X /= norms
        XT = np.ascontiguousarray(X.T)

        Y = np.zeros((n_docs, n_classes), dtype=np.float32)
        Y[np.arange(n_docs), [class_to_idx[lbl] for lbl in labels]] = 1.0

        counts = np.sum(Y, axis=0, keepdims=True)
        W = (XT @ Y) / counts
        w_norms = np.sqrt(np.einsum("ij,ij->j", W, W))[None, :]
        w_norms[w_norms == 0] = 1.0
        W = (W / w_norms) * np.float32(5.8)
        b = np.zeros(n_classes, dtype=np.float32)

        inv_n = np.float32(1.0 / max(1, n_docs))
        for lr in (0.42, 0.28, 0.18):
            logits = X @ W + b
            logits -= np.max(logits, axis=1, keepdims=True)
            exp_l = np.exp(logits)
            probs = exp_l / np.sum(exp_l, axis=1, keepdims=True)
            diff = (probs - Y) * inv_n
            W -= np.float32(lr) * np.sign(XT @ diff)
            b -= np.float32(lr) * np.sign(np.sum(diff, axis=0))

        self.weights = W
        self.bias = b
        self.fit_ms = (time.perf_counter() - t0) * 1000.0
        return self.fit_ms

    def _vectorize_one(self, text: str) -> tuple[np.ndarray, int]:
        feats = self._extract_ngrams(text)
        x = np.zeros(len(self.vocab), dtype=np.float32)
        vget = self.vocab.get
        cols = [c for c in (vget(g) for g in feats) if c is not None]
        if not cols:
            return x, 0
        x[cols] = 1.0
        x *= self.idf
        norm = float(np.linalg.norm(x))
        if norm > 0.0:
            x /= norm
        return x, len(cols)

    def predict_proba(self, text: str) -> list[tuple[str, float]]:
        if not self.classes:
            return []
        if self._sklearn_pipe is not None:
            probs = self._sklearn_pipe.predict_proba([text])[0]
            pairs = [(self.classes[i], float(probs[i])) for i in range(len(self.classes))]
            pairs.sort(key=lambda kv: kv[1], reverse=True)
            return pairs

        x, hits = self._vectorize_one(text)
        if hits == 0:
            uniform = 1.0 / float(len(self.classes))
            return [(c, uniform) for c in self.classes]

        logits = x @ self.weights + self.bias
        logits -= float(np.max(logits))
        exp_l = np.exp(logits)
        probs = exp_l / float(np.sum(exp_l))
        pairs = [(self.classes[i], float(probs[i])) for i in range(len(self.classes))]
        pairs.sort(key=lambda kv: kv[1], reverse=True)
        return pairs


class ThreeLayerParser:
    """Deterministic 3-layer zero-LLM intent classifier + slot extractor + disambiguation."""

    def __init__(
        self,
        dataset_path: Path | None = None,
        disambiguate_threshold: float = DISAMBIGUATE_THRESHOLD,
        fuzzy_threshold: float = FUZZY_THRESHOLD,
        db_path: Path | None = None,
        models_dir: Path | None = None,
        skills_dir: Path | None = None,
        async_onnx: bool = True,
    ) -> None:
        self.dataset_path = dataset_path or DATASET_PATH
        self.disambiguate_threshold = float(disambiguate_threshold)
        self.fuzzy_threshold = float(fuzzy_threshold)
        self.corrections = CorrectionMemory(db_path=db_path)
        self.registry = UnifiedToolRegistry(skills_dir=skills_dir)
        self.onnx_matcher = OnnxSemanticMatcher(models_dir=models_dir)

        raw = json.loads(self.dataset_path.read_text(encoding="utf-8"))
        self.intent_meta: dict[str, dict[str, Any]] = {}
        phrases: list[tuple[str, str]] = []
        required_slots_map: dict[str, list[str]] = {}

        for entry in list(raw.get("intents", [])) + self.registry.as_dataset_entries():
            intent = str(entry["intent"])
            if intent not in self.intent_meta:
                self.intent_meta[intent] = {
                    "label": str(entry.get("label", intent)),
                    "example_command": str(entry.get("example_command", "")),
                    "required_slots": list(entry.get("required_slots", [])),
                }
            required_slots_map[intent] = list(entry.get("required_slots", []))
            for ex in entry.get("examples", []):
                phrases.append((str(ex), intent))
        phrases.extend(self.registry.all_skill_phrases())

        # Include normalized + phonetic variants in fuzzy matcher for Whisper typo tolerance
        expanded_phrases: list[tuple[str, str]] = []
        seen_pf: set[tuple[str, str]] = set()
        for p, intent in phrases:
            expanded_phrases.append((p, intent))
            norm = normalize_colloquial(p)
            if norm and (norm, intent) not in seen_pf:
                seen_pf.add((norm, intent))
                expanded_phrases.append((norm, intent))
            pf = phonetic_fold(p)
            if pf and (pf, intent) not in seen_pf:
                seen_pf.add((pf, intent))
                expanded_phrases.append((pf, intent))

        self.regex_engine = RegexRuleEngine()
        self.fuzzy_matcher = FuzzyMatcher(expanded_phrases, threshold=self.fuzzy_threshold)
        self.classifier = TfIdfLogRegClassifier()
        fit_ms = self.classifier.fit(phrases)
        if async_onnx:
            threading.Thread(
                target=self.onnx_matcher.load_if_available,
                args=(phrases,),
                name="jarvis-onnx-nlu",
                daemon=True,
            ).start()
        else:
            self.onnx_matcher.load_if_available(phrases)
        self.slot_extractor = SlotExtractor(required_slots_map=required_slots_map)
        self._last_top_3: list[dict[str, Any]] = []
        log_stderr(
            f"ThreeLayerParser ready ({len(self.intent_meta)} intents, {len(phrases)} examples, "
            f"fit={fit_ms:.1f}ms, backend={self.classifier.backend_name}, onnx={self.onnx_matcher.ready}, async_onnx={async_onnx})",
            worker="stt_parser",
        )

    def _build_candidates(
        self,
        ranked_pairs: list[tuple[str, float]],
    ) -> list[dict[str, Any]]:
        cands: list[dict[str, Any]] = []
        seen: set[str] = set()
        for intent, conf in ranked_pairs:
            if intent in seen:
                continue
            seen.add(intent)
            meta = self.intent_meta.get(intent, {})
            cands.append(
                IntentCandidate(
                    intent=intent,
                    label=str(meta.get("label", intent)),
                    confidence=conf,
                    example_command=str(meta.get("example_command", "")),
                ).to_dict()
            )
            if len(cands) >= 3:
                break
        return cands

    def parse(self, text: str, **slot_kwargs: Any) -> ParseResult:
        t0 = time.perf_counter()
        raw = text.strip()
        if not raw:
            latency = (time.perf_counter() - t0) * 1000.0
            top_3 = self._build_candidates([("help", 0.3), ("note_create", 0.2), ("web_search", 0.1)])
            self._last_top_3 = top_3
            return ParseResult(
                intent="help",
                label=self.intent_meta["help"]["label"],
                confidence=0.0,
                layer="empty",
                slots={},
                missing_slots=[],
                slot_prompt=None,
                disambiguate=True,
                top_3=top_3,
                raw_text=raw,
                latency_ms=latency,
            )

        # Layer 0: Self-learning correction memory (user taught JARVIS this phrase)
        learned = self.corrections.lookup(raw)
        if learned is not None:
            intent = str(learned["target_intent"])
            conf = 0.98
            layer = "learned_memory"
            ranked = [(intent, conf)]
            slots = self.slot_extractor.extract_slots(raw, intent=intent, **slot_kwargs)
            if isinstance(learned.get("target_slots"), dict):
                slots = {**slots, **learned["target_slots"]}
            missing_slots, slot_prompt = self.slot_extractor.validate_slots(intent, slots)
            latency = (time.perf_counter() - t0) * 1000.0
            meta = self.intent_meta.get(intent, {})
            return ParseResult(
                intent=intent,
                label=str(meta.get("label", intent)),
                confidence=conf,
                layer=layer,
                slots=slots,
                missing_slots=missing_slots,
                slot_prompt=slot_prompt,
                disambiguate=False,
                top_3=[],
                raw_text=raw,
                latency_ms=latency,
            )

        repaired = repair_whisper_text(raw)
        norm = normalize_colloquial(raw)
        pf = phonetic_fold(raw)

        # Layer 1: Exact regex rules (on raw, repaired, and colloquial-normalized forms)
        l1 = self.regex_engine.match(raw) or self.regex_engine.match(repaired) or self.regex_engine.match(norm)
        if l1 is None and detect_math_expression(raw) is not None:
            l1 = ("calc_eval", 0.96)
        if l1 is not None:
            intent, conf = l1
            layer = "regex"
            ranked = [(intent, conf)]
        else:
            # Layer 2: Phonetic + colloquial fuzzy matching
            fuzzy_ranked = self.fuzzy_matcher.match(norm) or self.fuzzy_matcher.match(pf) or self.fuzzy_matcher.match(raw)
            if fuzzy_ranked and fuzzy_ranked[0][1] >= self.fuzzy_threshold:
                intent = fuzzy_ranked[0][0]
                conf = min(0.95, fuzzy_ranked[0][1] / 100.0)
                layer = "fuzzy"
                ranked = [(i, min(0.95, s / 100.0)) for i, s in fuzzy_ranked[:3]]
            elif self.onnx_matcher.ready:
                # Layer 3a: Multilingual ONNX semantic sentence embeddings
                sem_ranked = self.onnx_matcher.rank(norm or raw, top_k=3)
                intent, conf = sem_ranked[0]
                layer = "onnx_semantic"
                ranked = sem_ranked
            else:
                # Layer 3b: Pure-NumPy TF-IDF + Softmax Logistic Regression
                clf_ranked = self.classifier.predict_proba(norm or raw)
                intent, conf = clf_ranked[0]
                layer = "tfidf_logreg"
                ranked = clf_ranked[:3]

        disambiguate = conf < self.disambiguate_threshold
        top_3 = self._build_candidates(ranked) if disambiguate else []
        if disambiguate:
            self._last_top_3 = top_3

        slots = self.slot_extractor.extract_slots(raw, intent=intent, **slot_kwargs)
        missing_slots: list[str] = []
        slot_prompt: str | None = None
        if not disambiguate:
            missing_slots, slot_prompt = self.slot_extractor.validate_slots(intent, slots)

        latency = (time.perf_counter() - t0) * 1000.0
        meta = self.intent_meta.get(intent, {})
        return ParseResult(
            intent=intent,
            label=str(meta.get("label", intent)),
            confidence=conf,
            layer=layer,
            slots=slots,
            missing_slots=missing_slots,
            slot_prompt=slot_prompt,
            disambiguate=disambiguate,
            top_3=top_3,
            raw_text=raw,
            latency_ms=latency,
        )

    def resolve_disambiguation(self, choice: int | str) -> dict[str, Any] | None:
        idx_map = {"1": 0, "satu": 0, "pertama": 0, "first": 0, "2": 1, "dua": 1, "kedua": 1, "second": 1, "3": 2, "tiga": 2, "ketiga": 2, "third": 2}
        if isinstance(choice, int):
            idx = choice - 1
        else:
            idx = idx_map.get(str(choice).strip().lower(), -1)
        if 0 <= idx < len(self._last_top_3):
            return self._last_top_3[idx]
        return None
