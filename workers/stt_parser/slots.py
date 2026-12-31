"""Bilingual ID/EN slot extraction, natural time/date parsing, and missing-slot validation."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

ORDINAL_MAP: dict[str, int] = {
    "1": 1,
    "satu": 1,
    "pertama": 1,
    "kesatu": 1,
    "first": 1,
    "one": 1,
    "2": 2,
    "dua": 2,
    "kedua": 2,
    "second": 2,
    "two": 2,
    "3": 3,
    "tiga": 3,
    "ketiga": 3,
    "third": 3,
    "three": 3,
    "4": 4,
    "empat": 4,
    "keempat": 4,
    "fourth": 4,
    "four": 4,
    "5": 5,
    "lima": 5,
    "kelima": 5,
    "fifth": 5,
    "five": 5,
    "6": 6,
    "enam": 6,
    "six": 6,
    "7": 7,
    "tujuh": 7,
    "seven": 7,
    "8": 8,
    "delapan": 8,
    "eight": 8,
    "9": 9,
    "sembilan": 9,
    "nine": 9,
    "10": 10,
    "sepuluh": 10,
    "ten": 10,
}

WEEKDAY_MAP: dict[str, tuple[int, str]] = {
    "senin": (0, "MON"),
    "monday": (0, "MON"),
    "mon": (0, "MON"),
    "selasa": (1, "TUE"),
    "tuesday": (1, "TUE"),
    "tue": (1, "TUE"),
    "rabu": (2, "WED"),
    "wednesday": (2, "WED"),
    "wed": (2, "WED"),
    "kamis": (3, "THU"),
    "thursday": (3, "THU"),
    "thu": (3, "THU"),
    "jumat": (4, "FRI"),
    "jum'at": (4, "FRI"),
    "friday": (4, "FRI"),
    "fri": (4, "FRI"),
    "sabtu": (5, "SAT"),
    "saturday": (5, "SAT"),
    "sat": (5, "SAT"),
    "minggu": (6, "SUN"),
    "ahad": (6, "SUN"),
    "sunday": (6, "SUN"),
    "sun": (6, "SUN"),
}

APP_ALIASES: dict[str, str] = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "browser": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "firefox": "firefox",
    "vscode": "code",
    "vs code": "code",
    "visual studio code": "code",
    "code": "code",
    "cursor": "cursor",
    "notepad": "notepad",
    "explorer": "explorer",
    "file explorer": "explorer",
    "terminal": "wt",
    "windows terminal": "wt",
    "powershell": "powershell",
    "cmd": "cmd",
    "spotify": "spotify",
    "whatsapp": "whatsapp",
    "discord": "discord",
    "telegram": "telegram",
    "word": "winword",
    "microsoft word": "winword",
    "excel": "excel",
    "microsoft excel": "excel",
    "powerpoint": "powerpnt",
    "kalkulator": "calc",
    "calculator": "calc",
    "calc": "calc",
    "paint": "mspaint",
    "settings": "ms-settings:",
    "pengaturan windows": "ms-settings:",
    "task manager": "taskmgr",
}

FILE_EXT_PATTERN = r"(?:txt|md|pdf|docx|doc|csv|xlsx|xls|json|py|rs|ts|js|sh|ps1|bat|cmd|yml|yaml|toml|png|jpg|jpeg|wav|log)"

URL_RE = re.compile(
    r"(https?://[^\s\"'<>]+|\b(?:[a-z0-9-]+\.)+(?:com|org|net|io|dev|id|co\.id|ai|app|gov|edu)(?:/[^\s\"'<>]*)?)",
    re.IGNORECASE,
)
PATH_RE = re.compile(
    rf"(?:(?<=^)|(?<=[\s\"']))([a-zA-Z]:[\\/][^\s\"']+|(?:Vault|\.|~)/[^\s\"']+|[\w.-]+(?:[\\/][\w.-]+)+\.{FILE_EXT_PATTERN}\b|/[\w./-]+\.{FILE_EXT_PATTERN}\b|\b[\w.-]+\.{FILE_EXT_PATTERN}\b)",
    re.IGNORECASE,
)
TAG_RE = re.compile(r"#([a-zA-Z0-9_-]+)")
QUOTED_RE = re.compile(r'"([^"]+)"|\'([^\']+)\'')

SLOT_PROMPTS: dict[tuple[str, str], str] = {
    ("reminder_create", "message"): "Apa isi pengingat yang ingin dibuat?",
    ("reminder_create", "due_at"): "Kapan pengingat ini harus berbunyi? (contoh: besok jam 3 sore, 20 menit lagi)",
    ("note_create", "text"): "Apa isi catatan yang ingin disimpan?",
    ("note_append", "text"): "Teks apa yang ingin ditambahkan ke catatan?",
    ("note_search", "query"): "Kata kunci catatan apa yang ingin dicari?",
    ("note_delete", "query"): "Catatan mana yang ingin dihapus?",
    ("vault_search", "query"): "Nama atau kata kunci file apa yang ingin dicari?",
    ("docx_generate", "text"): "Judul atau isi dokumen Word apa yang ingin dibuat?",
    ("autotype", "text"): "Teks apa yang ingin diketikkan secara otomatis?",
    ("web_status", "url"): "URL website mana yang ingin dicek statusnya?",
    ("web_fetch", "url"): "URL halaman web mana yang ingin diambil kontennya?",
    ("web_search", "query"): "Apa yang ingin dicari di web?",
    ("gcal_create", "summary"): "Apa judul acara Google Calendar yang ingin dijadwalkan?",
    ("gcal_create", "due_at"): "Kapan jadwal acara Google Calendar tersebut?",
    ("gdocs_create", "text"): "Judul atau isi Google Docs apa yang ingin dibuat?",
    ("spotify_play", "query"): "Lagu atau playlist apa yang ingin diputar di Spotify?",
    ("youtube_search", "query"): "Video apa yang ingin dicari di YouTube?",
    ("knowledge_ask", "query"): "Apa pertanyaan yang ingin ditanyakan ke Second Brain?",
    ("select_card", "ordinal"): "Kartu nomor berapa yang ingin dibuka?",
    ("pin_card", "ordinal"): "Kartu nomor berapa yang ingin di-pin?",
    ("dev_run_script", "path"): "Path skrip apa yang ingin dijalankan?",
    ("app_open", "app"): "Aplikasi apa yang ingin dibuka?",
    ("app_close", "app"): "Aplikasi apa yang ingin ditutup?",
    ("calc_eval", "expression"): "Ekspresi matematika apa yang ingin dihitung?",
    ("task_create", "task_title"): "Apa nama tugas yang ingin ditambahkan?",
    ("web_open", "site"): "Website atau layanan apa yang ingin dibuka?",
}

GENERIC_SLOT_PROMPTS: dict[str, str] = {
    "text": "Teks atau isi perintahnya apa?",
    "message": "Pesannya apa?",
    "query": "Kata kunci pencariannya apa?",
    "due_at": "Kapan waktunya?",
    "url": "URL-nya apa?",
    "summary": "Judul acaranya apa?",
    "ordinal": "Nomor berapa yang dipilih?",
}


def format_utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class SlotExtractor:
    """Deterministic bilingual ID/EN slot extractor and missing-slot validator."""

    def __init__(self, required_slots_map: dict[str, list[str]] | None = None) -> None:
        self.required_slots_map: dict[str, list[str]] = required_slots_map or {}

    def extract_time(
        self, text: str, now_utc: datetime | None = None
    ) -> tuple[str | None, str | None, str]:
        """Parse natural ID/EN time expressions -> (due_at_iso, recurrence_rule, text_without_time)."""
        ref = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
        lower = text.lower()
        recurrence: str | None = None
        due_dt: datetime | None = None
        matched_spans: list[tuple[int, int]] = []

        # 1. Recurring interval: "setiap 30 menit" / "every 15 minutes" / "tiap 2 jam"
        m_int = re.search(
            r"\b(?:setiap|tiap|every)\s+(\d+)\s+(detik|second|seconds|menit|minute|minutes|jam|hour|hours)\b",
            lower,
        )
        if m_int:
            val = max(1, int(m_int.group(1)))
            unit = m_int.group(2)
            if unit.startswith(("detik", "sec")):
                recurrence = f"INTERVAL:{val}s"
                due_dt = ref + timedelta(seconds=val)
            elif unit.startswith(("menit", "min")):
                recurrence = f"INTERVAL:{val}m"
                due_dt = ref + timedelta(minutes=val)
            else:
                recurrence = f"INTERVAL:{val}h"
                due_dt = ref + timedelta(hours=val)
            matched_spans.append(m_int.span())

        # 2. Relative offset: "20 menit lagi", "2 jam lagi", "in 15 minutes", "in 2 hours"
        if due_dt is None:
            m_rel_id = re.search(
                r"\b(\d+)\s+(detik|menit|jam|hari)\s+lagi\b",
                lower,
            )
            m_rel_en = re.search(
                r"\bin\s+(\d+)\s+(seconds?|minutes?|mins?|hours?|hrs?|days?)\b",
                lower,
            )
            m_rel = m_rel_id or m_rel_en
            if m_rel:
                val = int(m_rel.group(1))
                unit = m_rel.group(2)
                if unit.startswith(("detik", "sec")):
                    due_dt = ref + timedelta(seconds=val)
                elif unit.startswith(("menit", "min")):
                    due_dt = ref + timedelta(minutes=val)
                elif unit.startswith(("jam", "hour", "hr")):
                    due_dt = ref + timedelta(hours=val)
                else:
                    due_dt = ref + timedelta(days=val)
                matched_spans.append(m_rel.span())

        # 3. Recurring daily / weekly
        if recurrence is None:
            m_daily = re.search(r"\b(?:setiap\s+hari|tiap\s+hari|every\s*day|daily)\b", lower)
            if m_daily:
                recurrence = "DAILY"
                matched_spans.append(m_daily.span())
            else:
                day_alts = "|".join(re.escape(k) for k in WEEKDAY_MAP)
                m_weekly = re.search(rf"\b(?:setiap|tiap|every)\s+(?:hari\s+)?({day_alts})\b", lower)
                if m_weekly:
                    target_wd, code = WEEKDAY_MAP[m_weekly.group(1)]
                    recurrence = f"WEEKLY:{code}"
                    matched_spans.append(m_weekly.span())
                    days_ahead = (target_wd - ref.weekday()) % 7
                    if days_ahead == 0:
                        days_ahead = 7
                    due_dt = ref + timedelta(days=days_ahead)

        # 4. Day anchor ("hari ini", "today", "besok", "tomorrow", "lusa") + explicit time ("jam 3 sore", "at 5pm", "jam 09:30")
        if due_dt is None or recurrence is not None:
            base_date = due_dt.date() if due_dt is not None else ref.date()
            day_matched = False

            m_day = re.search(r"\b(hari\s+ini|today|besok|tomorrow|lusa)\b", lower)
            if m_day:
                kw = re.sub(r"\s+", " ", m_day.group(1))
                if kw == "lusa":
                    base_date = ref.date() + timedelta(days=2)
                elif kw in ("besok", "tomorrow"):
                    base_date = ref.date() + timedelta(days=1)
                else:
                    base_date = ref.date()
                day_matched = True
                matched_spans.append(m_day.span())

            m_time_id = re.search(
                r"\b(?:jam|pukul)\s+(\d{1,2})(?:[:.](\d{2}))?\s*(pagi|siang|sore|malam|am|pm)?\b",
                lower,
            )
            m_time_en = re.search(
                r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b|\bat\s+(\d{1,2}):(\d{2})\b",
                lower,
            )

            hour: int | None = None
            minute: int = 0
            if m_time_id:
                hour = int(m_time_id.group(1))
                minute = int(m_time_id.group(2) or 0)
                meridiem = m_time_id.group(3)
                if meridiem in ("sore", "malam", "pm") and 1 <= hour < 12:
                    hour += 12
                elif meridiem == "siang" and 1 <= hour <= 4:
                    hour += 12
                elif meridiem in ("pagi", "am") and hour == 12:
                    hour = 0
                matched_spans.append(m_time_id.span())
            elif m_time_en:
                if m_time_en.group(1) is not None:
                    hour = int(m_time_en.group(1))
                    minute = int(m_time_en.group(2) or 0)
                    mer = m_time_en.group(3)
                    if mer == "pm" and hour < 12:
                        hour += 12
                    elif mer == "am" and hour == 12:
                        hour = 0
                else:
                    hour = int(m_time_en.group(4))
                    minute = int(m_time_en.group(5))
                matched_spans.append(m_time_en.span())
            elif day_matched:
                # Day part fallback ("besok pagi", "besok sore")
                m_part = re.search(r"\b(pagi|siang|sore|malam|morning|afternoon|evening|night)\b", lower)
                if m_part:
                    part = m_part.group(1)
                    hour = {"pagi": 8, "morning": 8, "siang": 12, "afternoon": 15, "sore": 16, "evening": 18, "malam": 20, "night": 20}[part]
                    matched_spans.append(m_part.span())
                else:
                    hour = 9

            if hour is not None and 0 <= hour <= 23 and 0 <= minute <= 59:
                candidate = datetime(
                    base_date.year,
                    base_date.month,
                    base_date.day,
                    hour,
                    minute,
                    0,
                    tzinfo=timezone.utc,
                )
                if not day_matched and recurrence is None and candidate <= ref:
                    candidate += timedelta(days=1)
                due_dt = candidate
            elif day_matched and due_dt is None:
                due_dt = datetime(base_date.year, base_date.month, base_date.day, 9, 0, 0, tzinfo=timezone.utc)

        if due_dt is None and recurrence == "DAILY":
            due_dt = ref + timedelta(days=1)

        cleaned = text
        if matched_spans:
            merged = sorted(matched_spans)
            parts: list[str] = []
            cursor = 0
            for s, e in merged:
                if s > cursor:
                    parts.append(text[cursor:s])
                cursor = max(cursor, e)
            if cursor < len(text):
                parts.append(text[cursor:])
            cleaned = re.sub(r"\s+", " ", " ".join(parts)).strip(" ,.-")

        return (format_utc_iso(due_dt) if due_dt is not None else None), recurrence, cleaned

    def extract_slots(
        self,
        text: str,
        intent: str | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        slots: dict[str, Any] = {}
        raw = text.strip()
        if not raw:
            return slots

        # Hashtags
        tags = TAG_RE.findall(raw)
        if tags:
            slots["tags"] = [t.lower() for t in tags]

        # URLs
        urls = URL_RE.findall(raw)
        if urls:
            url = urls[0]
            if not url.lower().startswith(("http://", "https://")):
                url = f"https://{url}"
            slots["url"] = url

        # File paths
        paths = PATH_RE.findall(raw)
        if paths:
            # Exclude bare domain names already matched as URL
            url_raw = urls[0] if urls else ""
            filtered = [p for p in paths if p != url_raw]
            if filtered:
                slots["path"] = filtered[0]

        # Quoted payload
        q_match = QUOTED_RE.search(raw)
        quoted_val: str | None = None
        if q_match:
            quoted_val = (q_match.group(1) or q_match.group(2) or "").strip()

        # Ordinals
        m_ord = re.search(
            r"\b(?:nomor|no\.?|number|yang|ke|pilihan|kartu|option|card)?\s*("
            + "|".join(re.escape(k) for k in ORDINAL_MAP)
            + r")\b",
            raw.lower(),
        )
        if m_ord:
            # Avoid grabbing time numbers for reminder_create/focus_start unless intent uses ordinal
            if intent in (None, "select_card", "pin_card", "clipboard_pin"):
                slots["ordinal"] = ORDINAL_MAP[m_ord.group(1)]

        # Numbers (e.g. volume, minutes, snooze)
        m_num = re.search(r"\b(\d+)\b", raw)
        if m_num:
            slots["number"] = int(m_num.group(1))

        # App alias (with colloquial phonetic repair)
        from workers.stt_parser.normalizer import repair_whisper_text
        from workers.stt_parser.semantic_nlu import detect_math_expression

        repaired_lower = repair_whisper_text(raw).lower()
        for alias, target in sorted(APP_ALIASES.items(), key=lambda kv: -len(kv[0])):
            if re.search(rf"\b{re.escape(alias)}\b", repaired_lower):
                slots["app"] = target
                slots["app_label"] = alias
                break
        if "app" not in slots and intent in ("app_open", "app_close"):
            m_app = re.search(
                r"\b(?:buka(?:kan|in)?|open|launch|start|tutup(?:in)?|close|matikan|matiin|hentikan|quit)\s+(?:aplikasi\s+|app\s+)?([a-zA-Z0-9._ -]{2,32})",
                repaired_lower,
            )
            if m_app:
                cand_app = re.sub(r"\s+(?:dong|deh|sih|ya|please|sekarang|dulu|tadi)$", "", m_app.group(1).strip())
                if cand_app:
                    slots["app"] = cand_app
                    slots["app_label"] = cand_app

        # Volume & brightness slots
        if intent == "win_volume" or "volume" in repaired_lower or "suara" in repaired_lower:
            if re.search(r"\b(?:unmute|nyalakan\s+suara|nyalain\s+suara|hidupkan\s+suara)\b", repaired_lower):
                slots["volume_action"] = "unmute"
            elif re.search(r"\b(?:mute|bisu(?:in)?|senyap(?:in)?|silent|matikan\s+suara|matiin\s+suara)\b", repaired_lower):
                slots["volume_action"] = "mute"
            elif re.search(r"\b(?:turun(?:kan|in)?|kecil(?:in|kan)|pelan(?:in)?|kurang(?:in)?|rendah(?:in)?|down|lower)\b", repaired_lower):
                step = int(m_num.group(1)) if m_num else (25 if re.search(r"\b(?:banyak|banget|drastis)\b", repaired_lower) else 10)
                slots["volume_action"] = "delta"
                slots["volume_delta"] = -step
            elif re.search(r"\b(?:naik(?:kan|in)?|gede(?:in)?|kenceng(?:in|kan)?|besar(?:in)?|keras(?:in)?|up|raise)\b", repaired_lower):
                step = int(m_num.group(1)) if m_num else (25 if re.search(r"\b(?:banyak|banget|drastis)\b", repaired_lower) else 10)
                slots["volume_action"] = "delta"
                slots["volume_delta"] = step
            elif m_num:
                slots["volume_action"] = "set"
                slots["volume_target"] = max(0, min(100, int(m_num.group(1))))

        if intent == "win_brightness" or "kecerahan" in repaired_lower or "brightness" in repaired_lower or "redup" in repaired_lower or "gelapin" in repaired_lower or "terangin" in repaired_lower:
            if re.search(r"\b(?:turun(?:kan|in)?|redup(?:in|kan)?|gelap(?:in|kan)?|kurang(?:in)?|lower|down)\b", repaired_lower):
                step = int(m_num.group(1)) if m_num else (25 if "banyak" in repaired_lower else 15)
                slots["brightness_action"] = "delta"
                slots["brightness_delta"] = -step
            elif re.search(r"\b(?:naik(?:kan|in)?|terang(?:in|kan)?|cerah(?:in|kan)?|up|raise|increase)\b", repaired_lower):
                step = int(m_num.group(1)) if m_num else (25 if "banyak" in repaired_lower else 15)
                slots["brightness_action"] = "delta"
                slots["brightness_delta"] = step
            elif m_num:
                slots["brightness_action"] = "set"
                slots["brightness_target"] = max(5, min(100, int(m_num.group(1))))

        # Media slots
        if intent == "win_media":
            if re.search(r"\b(?:next|selanjutnya|berikutnya|skip)\b", repaired_lower):
                slots["media_action"] = "next"
            elif re.search(r"\b(?:prev|previous|sebelumnya|mundur)\b", repaired_lower):
                slots["media_action"] = "prev"
            else:
                slots["media_action"] = "play_pause"

        # Window control slots
        if intent == "win_window":
            if re.search(r"\b(?:kiri|left)\b", repaired_lower):
                slots["window_action"] = "snap_left"
            elif re.search(r"\b(?:kanan|right)\b", repaired_lower):
                slots["window_action"] = "snap_right"
            elif re.search(r"\b(?:minimize|desktop|bersihkan\s+layar)\b", repaired_lower):
                slots["window_action"] = "minimize_all"
            elif re.search(r"\b(?:maximize|perbesar|full\s+screen)\b", repaired_lower):
                slots["window_action"] = "maximize"
            elif re.search(r"\b(?:tutup|close)\b", repaired_lower):
                slots["window_action"] = "close_active"

        # Math expression slot
        math_expr = detect_math_expression(raw)
        if math_expr:
            slots["expression"] = math_expr

        # Timer seconds slot (supports "1 jam 15 menit", "setengah jam", "5 menit", "30 detik")
        if intent in (None, "timer_set"):
            total_s = 0
            if re.search(r"\bsetengah\s+jam\b", repaired_lower):
                total_s += 1800
            for m_t in re.finditer(
                r"\b(\d+)\s*(detik|second|seconds|sec|dtk|menit|minute|minutes|min|mins|mnt|jam|hour|hours|hr|hrs)\b",
                repaired_lower,
            ):
                val = max(1, int(m_t.group(1)))
                unit = m_t.group(2)
                if unit.startswith(("detik", "sec", "dtk")):
                    total_s += val
                elif unit.startswith(("menit", "min", "mnt")):
                    total_s += val * 60
                else:
                    total_s += val * 3600
            if total_s > 0:
                slots["timer_seconds"] = total_s

        # Web open site / browser extraction ("buka spotify di chrome", "buka google")
        if intent == "web_open":
            m_br = re.search(r"\b(?:di|in|via|pakai|using)\s+(chrome|edge|firefox)\b", repaired_lower)
            if m_br:
                slots["browser"] = m_br.group(1)
            known_sites = (
                "google translate|google drive|google calendar|google maps|whatsapp web|"
                "google|youtube|spotify|github|gmail|maps|drive|gdrive|calendar|gcal|"
                "notion|figma|canva|instagram|tiktok|twitter|reddit|linkedin|netflix|"
                "tokopedia|shopee|wikipedia|translate|x"
            )
            m_site = re.search(rf"\b({known_sites})\b", repaired_lower)
            if m_site:
                slots["site"] = m_site.group(1)
            elif slots.get("url"):
                slots["site"] = slots["url"]

        # Task slots (title, priority, id)
        if intent in ("task_create", "task_complete", "task_delete"):
            if re.search(r"\b(?:penting|mendesak|urgent|high\s+priority|prioritas\s+tinggi)\b", repaired_lower):
                slots["task_priority"] = "high"
            elif re.search(r"\b(?:rendah|santai|low\s+priority|prioritas\s+rendah)\b", repaired_lower):
                slots["task_priority"] = "low"
            if intent in ("task_complete", "task_delete") and m_num:
                slots["task_id"] = int(m_num.group(1))
            t_clean = re.sub(
                r"^(?:tolong\s+|please\s+|coba\s+)?(?:tambah(?:kan|in)?|buat|bikin|catat|add|create|new|"
                r"selesaikan|tandai(?:\s+selesai)?|beresin|tutup|complete|finish|mark(?:\s+as\s+done)?|check\s+off|"
                r"hapus|buang|delete|remove|cancel)\s+(?:ke\s+(?:daftar\s+)?)?"
                r"(?:daftar\s+)?(?:tugas|task|todo|to-do|kerjaan)(?:\s+(?:baru|nomor|no\.?|selesai|done|prioritas\s+\w+|high\s+priority|low\s+priority))?\s*",
                "",
                repaired_lower,
                flags=re.IGNORECASE,
            ).strip(" :,-")
            if t_clean and t_clean not in ("baru", "selesai", "done", "tugas", "task", "todo"):
                slots["task_title"] = t_clean

        # Unit conversion slots ("konversi 10 km ke mil", "30 c ke f")
        if intent == "unit_convert":
            unit_alt = r"celsius|fahrenheit|kelvin|menit|detik|mil|min|jam|km|cm|mm|mi|ft|in|kg|mg|lb|oz|tb|gb|mb|kb|m|g|b|c|f|k|h|s"
            m_uc = re.search(
                rf"(-?\d+(?:[.,]\d+)?)\s*({unit_alt})\b\s*(?:ke|to|jadi|berapa|=)\s*({unit_alt})\b",
                repaired_lower,
            )
            if m_uc:
                unit_norm = {
                    "mil": "mi", "celsius": "c", "fahrenheit": "f", "kelvin": "k",
                    "jam": "h", "menit": "min", "detik": "s",
                }
                slots["unit_value"] = float(m_uc.group(1).replace(",", "."))
                slots["from_unit"] = unit_norm.get(m_uc.group(2), m_uc.group(2))
                slots["to_unit"] = unit_norm.get(m_uc.group(3), m_uc.group(3))

        # Routine trigger / name
        if intent == "routine_run":
            m_mode = re.search(r"\b(?:mode|routine|rutinitas)\s+([a-zA-Z0-9 _-]+)", repaired_lower)
            if m_mode:
                slots["routine_name"] = m_mode.group(0).strip()
        if intent == "routine_create":
            m_rc = re.search(
                r"(?:kalau|jika)\s+(?:aku|saya|gue)\s+bilang\s+([^,]+?)\s*(?:,| maka | lalu | terus | buka )",
                repaired_lower,
            )
            if m_rc:
                slots["routine_name"] = m_rc.group(1).strip()

        # v4.0 Weather city, folder open, password generator slots
        if intent == "weather_check":
            m_city = re.search(
                r"\b(?:cuaca|weather|suhu|temperature)\s+(?:di|in|at)\s+([a-zA-Z][a-zA-Z\s]{1,28})",
                repaired_lower,
            ) or re.search(
                r"\b(?:cuaca|weather)\s+(?!hari\s+ini|sekarang|saat\s+ini|today|forecast|di\s+luar|cek|info|ramalan)([a-zA-Z]{3,24})\b",
                repaired_lower,
            )
            if m_city:
                city = re.sub(r"\s+(?:hari\s+ini|sekarang|saat\s+ini|today|dong|ya)$", "", m_city.group(1).strip())
                if city and city not in ("dan", "yang", "apa", "cek", "saat", "ini"):
                    slots["city"] = city.title()

        if intent == "folder_open":
            m_fld = re.search(
                r"\b(downloads?|unduhan|dokumen|documents?|desktop|pictures?|gambar|videos?|musik|music|vault)\b",
                repaired_lower,
            )
            if m_fld:
                slots["folder"] = m_fld.group(1).lower()

        if intent == "password_gen":
            slots["passphrase"] = "passphrase" in repaired_lower
            if slots["passphrase"]:
                m_w = re.search(r"\b(\d+)\s*(?:kata|words?)\b", repaired_lower)
                if m_w:
                    slots["words"] = max(3, min(10, int(m_w.group(1))))
            elif m_num:
                slots["length"] = max(8, min(64, int(m_num.group(1))))

        # Natural time/date
        due_at, recurrence, text_no_time = self.extract_time(raw, now_utc=now_utc)
        if due_at:
            slots["due_at"] = due_at
        if recurrence:
            slots["recurrence_rule"] = recurrence

        # Payload text extraction tailored by intent
        payload = quoted_val if quoted_val is not None else self._extract_payload(text_no_time, intent)
        if payload:
            slots["text"] = payload
            if intent == "reminder_create":
                slots["message"] = payload
            elif intent == "gcal_create":
                slots["summary"] = payload
            elif intent in ("note_search", "note_delete", "vault_search", "web_search", "youtube_search", "spotify_play", "knowledge_ask", "knowledge_search"):
                slots["query"] = payload

        return slots

    def _extract_payload(self, text: str, intent: str | None) -> str:
        cleaned = TAG_RE.sub("", text).strip()
        if urls := URL_RE.findall(cleaned):
            for u in urls:
                cleaned = cleaned.replace(u, "")
        cleaned = re.sub(r"\s+", " ", cleaned).strip()

        prefixes = [
            r"^(?:tolong\s+|please\s+)?(?:jarvis\s+)?(?:ingatkan|ingetin)(?:\s+(?:aku|saya|gue|me))?(?:\s+(?:untuk|to))?(?:\s+|$)",
            r"^(?:tolong\s+|please\s+)?(?:remind\s+me)(?:\s+(?:to|about))?(?:\s+|$)",
            r"^(?:tolong\s+|please\s+)?(?:pasang|buat|bikin|set|create)\s+(?:pengingat|reminder|alarm)(?:\s+(?:untuk|to|about))?(?:\s+|$)",
            r"^(?:tolong\s+|please\s+)?(?:tambahkan|tambahin|tambah|append|add)\s+(?:baris\s+)?(?:ke|to)\s+(?:catatan|note)(?:\s+(?:tadi|barusan|ini|itu))?(?:\s+|$)",
            r"^(?:tolong\s+|please\s+)?(?:catat|buat\s+catatan|bikin\s+note|tulis(?:kan)?\s+catatan|simpan\s+catatan|create\s+a?\s*note|take\s+a?\s*note|new\s+note|save\s+note|write\s+down(?:\s+this\s+note)?)(?:\s+(?:tentang|about|baru))?(?:\s+|$)",
            r"^(?:tolong\s+|please\s+)?(?:cari\s+catatan|search\s+notes?|find\s+note|hapus\s+catatan|delete\s+note)(?:\s+(?:tentang|about))?(?:\s+|$)",
            r"^(?:tolong\s+|please\s+)?(?:cari\s+file|search\s+(?:vault\s+)?files?|find\s+file)(?:\s+(?:tentang|for|about))?(?:\s+|$)",
            r"^(?:tolong\s+|please\s+)?(?:cari\s+di\s+(?:google|web)|search\s+(?:the\s+)?web|web\s+search|google\s+search|carikan(?:\s+artikel)?|searching)(?:\s+(?:tentang|mengenai|for|about))?(?:\s+|$)",
            r"^(?:tolong\s+|please\s+)?(?:cari\s+(?:video\s+)?(?:di\s+)?youtube|youtube\s+search|search\s+youtube|find\s+youtube\s+video)(?:\s+(?:tentang|about|for))?(?:\s+|$)",
            r"^(?:tolong\s+|please\s+)?(?:putar(?:kan)?|mainkan|stel|play)(?:\s+(?:lagu|musik|song|music|playlist))?(?:\s+(?:di\s+spotify|on\s+spotify))?(?:\s+|$)",
            r"^(?:tolong\s+|please\s+)?(?:ketikkan|ketik(?:\s+otomatis)?|autotype|auto\s+type|type(?:\s+this)?(?:\s+out)?)(?:\s+(?:teks\s+ini|teks\s+berikut|ini))?(?:\s+|$)",
            r"^(?:tolong\s+|please\s+)?(?:buat|bikin|create|generate)\s+(?:dokumen\s+word|file\s+docx|word\s+document|docx(?:\s+report)?|google\s+docs?(?:\s+baru)?|gdocs?)(?:\s+(?:berjudul|tentang|titled))?(?:\s+|$)",
            r"^(?:tolong\s+|please\s+)?(?:jadwalkan|schedule|create\s+(?:google\s+)?calendar\s+(?:event|meeting)|buat\s+acara\s+(?:di\s+)?kalender)(?:\s+(?:tentang|for|about))?(?:\s+|$)",
            r"^(?:tolong\s+|please\s+)?(?:tanya\s+(?:second\s+brain|knowledge\s+base)|ask\s+(?:my\s+)?(?:knowledge\s+base|second\s+brain))(?:\s+(?:tentang|about))?(?:\s+|$)",
        ]
        prev = cleaned
        for pat in prefixes:
            cand = re.sub(pat, "", cleaned, flags=re.IGNORECASE).strip(" :,-")
            if cand != cleaned:
                cleaned = cand
                break

        # Also strip trailing "di spotify" / "di youtube"
        cleaned = re.sub(r"\s+(?:di|on)\s+(?:spotify|youtube)\s*$", "", cleaned, flags=re.IGNORECASE).strip()

        # If stripping removed everything (e.g. bare "buat catatan"), payload is empty -> triggers missing slot!
        if not cleaned or cleaned.lower() in ("catatan", "note", "notes", "pengingat", "reminder", "teks", "text", "lagu", "music", "video", "ini", "itu", "tadi", "barusan", "yang tadi", "terakhir"):
            # Keep anaphoric tokens if intent is note_append or autotype so context resolver can fill them, otherwise empty
            if prev.lower() in ("ini", "itu") or (intent in ("autotype", "note_append") and cleaned.lower() in ("ini", "itu", "tadi", "barusan", "yang tadi")):
                return cleaned
            return ""
        return cleaned

    def validate_slots(
        self,
        intent: str,
        slots: dict[str, Any],
        required_slots: list[str] | None = None,
    ) -> tuple[list[str], str | None]:
        req = required_slots if required_slots is not None else self.required_slots_map.get(intent, [])
        missing: list[str] = []
        for slot_name in req:
            val = slots.get(slot_name)
            if val is None or (isinstance(val, str) and not val.strip()):
                missing.append(slot_name)

        if not missing:
            return [], None

        first = missing[0]
        prompt = SLOT_PROMPTS.get((intent, first)) or GENERIC_SLOT_PROMPTS.get(
            first, f"Mohon lengkapi nilai untuk '{first}'."
        )
        return missing, prompt
