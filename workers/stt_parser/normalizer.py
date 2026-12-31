"""Colloquial Indonesian / English / Jaksel text normalizer & Whisper phonetic repair (Zero-LLM)."""

from __future__ import annotations

import re

# Filler / politeness / wake-word tokens stripped before intent classification
_FILLER_RE = re.compile(
    r"\b(?:eh+|em+|uh+|um+|hmm+|hey\s+jarvis|hei\s+jarvis|halo\s+jarvis|hi\s+jarvis|jarvis|"
    r"tolong|tolongin|coba|dong|deh|sih|ya+|yah+|nih|lah|kan|please|pls|plz|"
    r"bisa\s+(?:gak|nggak|engga|ga|tolong)|aku\s+mau|saya\s+mau|gue\s+mau|gw\s+mau|"
    r"minta\s+tolong|bantuin|bantu\s+dong|can\s+you|could\s+you|would\s+you)\b",
    re.IGNORECASE,
)

# Common Faster-Whisper mis-transcriptions for Indonesian/English apps & commands
_PHONETIC_FIXES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:gugel\s+krom|google\s+krom|krom|krum|krome|crome|chome)\b", re.I), "chrome"),
    (re.compile(r"\b(?:gugel\s+edg|maikrosof\s+edg|edje)\b", re.I), "edge"),
    (re.compile(r"\b(?:fayerfoks|fairfoks|fire\s+fox|mozila)\b", re.I), "firefox"),
    (re.compile(r"\b(?:vi\s*es\s*kod|vs\s+code|vsc|viscode|visual\s+studio\s+code)\b", re.I), "vscode"),
    (re.compile(r"\b(?:noteped|notped|note\s+pad|notespad)\b", re.I), "notepad"),
    (re.compile(r"\b(?:spotifay|spotifi|spoti\s*fy)\b", re.I), "spotify"),
    (re.compile(r"\b(?:yutub|yu\s*tub|utube|you\s+tube)\b", re.I), "youtube"),
    (re.compile(r"\b(?:watsap|wa\b|whats\s*app|wats\s*app)\b", re.I), "whatsapp"),
    (re.compile(r"\b(?:diskord|dis\s*cord)\b", re.I), "discord"),
    (re.compile(r"\b(?:eks\s*plorer|file\s+eksplorer|eksplorer)\b", re.I), "explorer"),
    (re.compile(r"\b(?:kalku|kal\s*kulator)\b", re.I), "kalkulator"),
    (re.compile(r"\b(?:skrin\s*shot|skrinshot|ssan|tangkapan\s+layar)\b", re.I), "screenshot"),
    (re.compile(r"\b(?:batre|batere|batrai|betre)\b", re.I), "baterai"),
    (re.compile(r"\b(?:folum|volum|folume)\b", re.I), "volume"),
    (re.compile(r"\b(?:braitnes|braitnis|britnes)\b", re.I), "brightness"),
    (re.compile(r"\b(?:skrip|skript)\b", re.I), "script"),
    (re.compile(r"\b(?:rutin|rutinitas)\b", re.I), "routine"),
    (re.compile(r"\b(?:notifikasi|notif)\b", re.I), "notifikasi"),
    (re.compile(r"\b(?:alaram|alram|alarem)\b", re.I), "alarm"),
    (re.compile(r"\b(?:pomodorro|pomodro|pomadoro)\b", re.I), "pomodoro"),
    (re.compile(r"\b(?:gugel|googl|gugle)\b", re.I), "google"),
    (re.compile(r"\b(?:mnt|mnit)\b", re.I), "menit"),
    (re.compile(r"\b(?:dtk|dtik)\b", re.I), "detik"),
    (re.compile(r"\bbrp\b", re.I), "berapa"),
    (re.compile(r"\bskrg\b", re.I), "sekarang"),
    (re.compile(r"\bbsk\b", re.I), "besok"),
    (re.compile(r"\bygt\b", re.I), "yang"),
    (re.compile(r"\byg\b", re.I), "yang"),
    (re.compile(r"\butk\b", re.I), "untuk"),
    (re.compile(r"\bdgn\b", re.I), "dengan"),
    (re.compile(r"\bbgt\b", re.I), "banget"),
    (re.compile(r"\bsm\b", re.I), "sama"),
    (re.compile(r"\b(?:to[\s-]*do|tugasku)\b", re.I), "todo"),
]

# Spoken Indonesian verb synonyms -> canonical command forms (preserves meaning, broadens recall)
_SYNONYMS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:kecilin|kecilkan|turunin|pelanin|kurangin|rendahin|volume\s+down|lower)\b", re.I), "turunkan"),
    (re.compile(r"\b(?:gedein|kencengin|kencangkan|besarin|naikin|kerasin|tinggiin|volume\s+up|raise)\b", re.I), "naikkan"),
    (re.compile(r"\b(?:redupin|redupkan|gelapin|gelapkan)\b", re.I), "turunkan kecerahan"),
    (re.compile(r"\b(?:terangin|terangkan|cerahin|cerahkan)\b", re.I), "naikkan kecerahan"),
    (re.compile(r"\b(?:bisuin|senyapin|silentkan|diamkan\s+suara|matikan\s+suara|matiin\s+suara)\b", re.I), "mute volume"),
    (re.compile(r"\b(?:nyalakan\s+suara|nyalain\s+suara|hidupkan\s+suara|unmute\s+suara)\b", re.I), "unmute volume"),
    (re.compile(r"\b(?:bukain|bukakan|jalanin|nyalain|buka\s+app|buka\s+aplikasi|launch|start\s+app)\b", re.I), "buka"),
    (re.compile(r"\b(?:tutupin|matiin|matikan|hentikan|close\s+app|quit)\b", re.I), "tutup"),
    (re.compile(r"\b(?:bikinin|bikin|buatin|tulisin|catetin)\b", re.I), "buat"),
    (re.compile(r"\b(?:itungin|hitungin|itung|berapa\s+hasil(?:nya)?)\b", re.I), "hitung"),
    (re.compile(r"\b(?:suaranya|suara|audio|sound)\b", re.I), "volume"),
    (re.compile(r"\b(?:terangnya|terang\s+layar|cahaya\s+layar|layar\s+terang|kecerahan\s+layar)\b", re.I), "kecerahan"),
    (re.compile(r"\b(?:sekarang\s+jam\s+berapa|jam\s+brp|pukul\s+berapa|what\s+time\s+is\s+it|current\s+time)\b", re.I), "jam berapa"),
    (re.compile(r"\b(?:hari\s+ini\s+tanggal\s+berapa|tgl\s+brp|tanggal\s+berapa|what\s+date\s+is\s+it|today\s+date)\b", re.I), "tanggal berapa"),
    (re.compile(r"\b(?:dikit|sedikit|agak|pelan)\b", re.I), "sedikit"),
    (re.compile(r"\b(?:banyak|banget|poll|maksimal|full)\b", re.I), "banyak"),
    (re.compile(r"\b(?:kali|dikali)\b", re.I), "*"),
    (re.compile(r"\b(?:dibagi|bagi)\b", re.I), "/"),
    (re.compile(r"\b(?:ditambah|tambah|plus)\b", re.I), "+"),
    (re.compile(r"\b(?:dikurang|dikurangi|kurang|minus)\b", re.I), "-"),
]

# Indonesian/Malay phonetic folding for STT-tolerant fuzzy matching
_PHONETIC_CHAR_RULES: list[tuple[str, str]] = [
    ("sy", "s"),
    ("kh", "k"),
    ("ph", "f"),
    ("ch", "c"),
    ("oe", "u"),
    ("dj", "j"),
    ("tj", "c"),
    ("ee", "i"),
    ("oo", "u"),
    ("y", "i"),
    ("q", "k"),
    ("c", "k"),
    ("v", "f"),
    ("z", "s"),
    ("x", "ks"),
]


def repair_whisper_text(text: str) -> str:
    """Repair common Whisper Indonesian/English phonetic slips while preserving payload case/symbols."""
    out = text.strip()
    for pat, repl in _PHONETIC_FIXES:
        out = pat.sub(repl, out)
    return re.sub(r"\s+", " ", out).strip()


def normalize_colloquial(text: str, *, expand_math: bool = False) -> str:
    """Normalize colloquial ID/EN/Jaksel phrasing into cleaner canonical form for NLU matching."""
    out = repair_whisper_text(text)
    out = re.sub(r"[^\w\s#/:.%+\-*'\"=?!]", " ", out)
    out = _FILLER_RE.sub(" ", out)

    for pat, repl in _SYNONYMS:
        if repl in ("*", "/", "+", "-") and not expand_math:
            continue
        out = pat.sub(repl, out)

    out = re.sub(r"\s+", " ", out).strip()
    # Keep original repaired text if filler removal emptied the string (e.g. "jarvis")
    if not out:
        return repair_whisper_text(text).lower()
    return out.lower()


def phonetic_fold(text: str) -> str:
    """Convert text into an Indonesian-aware phonetic skeleton for typo/STT-error fuzzy matching."""
    s = normalize_colloquial(text).lower()
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    for src, dst in _PHONETIC_CHAR_RULES:
        s = s.replace(src, dst)
    # Collapse repeated letters ("bukaa" -> "buka")
    s = re.sub(r"(.)\1+", r"\1", s)
    return re.sub(r"\s+", " ", s).strip()


def strip_conversational_prefix(text: str) -> str:
    """Lightly strip wake word/fillers while keeping original casing for notes, search queries, and titles."""
    out = _FILLER_RE.sub(" ", text.strip())
    return re.sub(r"\s+", " ", out).strip(" ,.-?!")
