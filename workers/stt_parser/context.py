"""10-item FIFO Context Stack with anaphora resolution and quote/URL-safe ChainedSplitter."""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True)
class ContextItem:
    item_type: str
    title: str
    path: str | None = None
    text: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_type": self.item_type,
            "title": self.title,
            "path": self.path,
            "text": self.text,
            "meta": self.meta,
            "created_at": self.created_at,
        }

    def reference_value(self) -> str:
        return self.path or self.text or self.title


class ContextStack:
    """10-item FIFO context stack for resolving anaphoric voice references."""

    def __init__(self, max_items: int = 10) -> None:
        self.max_items = max(1, int(max_items))
        self._items: deque[ContextItem] = deque(maxlen=self.max_items)

    def push(
        self,
        item_type: str,
        title: str,
        path: str | None = None,
        text: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> ContextItem:
        item = ContextItem(
            item_type=item_type.strip().lower(),
            title=title,
            path=path,
            text=text,
            meta=dict(meta or {}),
        )
        self._items.append(item)
        return item

    def list_items(self) -> list[dict[str, Any]]:
        # Newest first for display/inspection
        return [item.to_dict() for item in reversed(self._items)]

    def clear(self) -> None:
        self._items.clear()

    def latest(self, item_types: tuple[str, ...] | None = None) -> ContextItem | None:
        for item in reversed(self._items):
            if item_types is None or item.item_type in item_types:
                return item
        return None

    def resolve_anaphora(self, text: str) -> tuple[str, dict[str, Any] | None]:
        """Resolve 'ini', 'itu', 'yang tadi', 'barusan', 'screenshot barusan', 'catatan tadi', etc."""
        if not self._items or not text.strip():
            return text, None

        specific_rules: list[tuple[re.Pattern[str], tuple[str, ...]]] = [
            (
                re.compile(r"\b(?:screenshot|tangkapan\s+layar|foto\s+layar)\s+(?:barusan|tadi|terakhir|itu|ini)\b", re.I),
                ("screenshot", "image"),
            ),
            (
                re.compile(r"\b(?:catatan|note)\s+(?:barusan|tadi|terakhir|itu|ini)\b", re.I),
                ("note",),
            ),
            (
                re.compile(r"\b(?:clipboard|salinan)\s+(?:barusan|tadi|terakhir|itu|ini)\b", re.I),
                ("clipboard",),
            ),
            (
                re.compile(r"\b(?:file|dokumen|berkas|document)\s+(?:barusan|tadi|terakhir|itu|ini)\b", re.I),
                ("file", "doc", "docx", "pdf", "note", "screenshot"),
            ),
        ]

        resolved = text
        matched_item: ContextItem | None = None

        for pat, types in specific_rules:
            if pat.search(resolved):
                cand = self.latest(types)
                if cand is not None:
                    ref_val = cand.reference_value()
                    resolved = pat.sub(ref_val, resolved, count=1)
                    matched_item = cand
                    break

        if matched_item is None:
            generic_pat = re.compile(
                r"\b(yang\s+tadi|hasil(?:nya)?(?:\s+tadi|\s+barusan)?|barusan|tadi|this|that|it|the\s+last\s+one|ini|itu)\b",
                re.I,
            )
            m = generic_pat.search(resolved)
            if m:
                cand = self.latest()
                if cand is not None:
                    ref_val = cand.reference_value()
                    # Only replace standalone anaphoric words when they aren't demonstratives modifying a noun
                    token = m.group(1).lower()
                    tail = resolved[m.end() :].lstrip()
                    is_modifier = token in ("ini", "itu", "this", "that") and bool(
                        re.match(r"^[a-z0-9_#-]+", tail, re.I)
                    ) and not re.match(
                        r"^(?:terus|lalu|kemudian|dan|sama|ke|to|into|di|on|for|untuk)\b",
                        tail,
                        re.I,
                    )
                    if not is_modifier:
                        resolved = resolved[: m.start()] + ref_val + resolved[m.end() :]
                        matched_item = cand

        return re.sub(r"\s+", " ", resolved).strip(), (matched_item.to_dict() if matched_item else None)

    def resolve_anaphora_for_step(
        self,
        text: str,
        intent: str,
        slots: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Resolve anaphora after intent classification into slots without destroying intent keywords."""
        new_slots = dict(slots)
        if not self._items or not text.strip():
            return new_slots, None

        specific_rules: list[tuple[re.Pattern[str], tuple[str, ...]]] = [
            (
                re.compile(r"\b(?:screenshot|tangkapan\s+layar|foto\s+layar)\s+(?:barusan|tadi|terakhir|itu|ini)\b", re.I),
                ("screenshot", "image"),
            ),
            (
                re.compile(r"\b(?:catatan|note)\s+(?:barusan|tadi|terakhir|itu|ini)\b", re.I),
                ("note",),
            ),
            (
                re.compile(r"\b(?:clipboard|salinan)\s+(?:barusan|tadi|terakhir|itu|ini)\b", re.I),
                ("clipboard",),
            ),
            (
                re.compile(r"\b(?:file|dokumen|berkas|document)\s+(?:barusan|tadi|terakhir|itu|ini)\b", re.I),
                ("file", "doc", "docx", "pdf", "note", "screenshot"),
            ),
        ]

        matched_item: ContextItem | None = None
        for pat, types in specific_rules:
            if pat.search(text):
                cand = self.latest(types)
                if cand is not None:
                    matched_item = cand
                    break

        if matched_item is None:
            generic_pat = re.compile(
                r"\b(yang\s+tadi|hasil(?:nya)?(?:\s+tadi|\s+barusan)?|barusan|tadi|this|that|it|the\s+last\s+one|ini|itu)\b",
                re.I,
            )
            m = generic_pat.search(text)
            if m:
                token = m.group(1).lower()
                tail = text[m.end() :].lstrip()
                is_modifier = token in ("ini", "itu", "this", "that") and bool(
                    re.match(r"^[a-z0-9_#-]+", tail, re.I)
                ) and not re.match(
                    r"^(?:terus|lalu|kemudian|dan|sama|ke|to|into|di|on|for|untuk|soal)\b",
                    tail,
                    re.I,
                )
                if not is_modifier:
                    preferred_types: tuple[str, ...] | None = None
                    if intent in ("note_append", "note_delete"):
                        preferred_types = ("note",)
                    elif intent == "ocr_screen":
                        preferred_types = ("screenshot", "image")
                    elif intent == "ask_file":
                        preferred_types = ("file", "doc", "docx", "pdf", "note", "screenshot")
                    matched_item = (self.latest(preferred_types) if preferred_types else None) or self.latest()

        if matched_item is None:
            return new_slots, None

        # Never leak context items into non-file / OS / web / timer slots.
        non_context_intents = {
            "app_open", "app_close", "web_open", "win_volume", "win_brightness",
            "win_media", "win_window", "win_control", "time_now", "sys_info",
            "calc_eval", "unit_convert", "timer_set", "timer_status", "timer_cancel",
            "focus_start", "focus_pause", "focus_stop", "focus_status",
            "task_create", "task_list", "task_complete", "task_delete",
            "greeting_smalltalk", "help", "dismiss", "undo",
        }
        if intent in non_context_intents:
            return new_slots, None

        ref_val = matched_item.reference_value()
        new_slots["target_ref"] = ref_val
        if matched_item.path and not new_slots.get("path") and intent in ("ask_file", "ocr_screen", "qr_scan", "vault_search", "docx_generate", "dev_run_script", "note_delete", "note_append"):
            new_slots["path"] = matched_item.path

        if intent == "autotype":
            # Prefer note/clipboard/OCR text content over raw file path when auto-typing!
            content = matched_item.text if (matched_item.text and matched_item.text.strip()) else None
            if content is None:
                content = matched_item.title or ref_val
            new_slots["text"] = content
        elif intent == "note_append":
            if matched_item.title:
                new_slots["target_title"] = matched_item.title
            if new_slots.get("text", "").strip().lower() in ("ini", "itu", "tadi", "barusan", "yang tadi"):
                new_slots.pop("text", None)
        elif intent in ("note_delete", "note_search"):
            q = str(new_slots.get("query", "")).strip().lower()
            if not q or q in ("ini", "itu", "tadi", "barusan", "yang tadi", "terakhir"):
                new_slots["query"] = matched_item.title or ref_val
        elif intent == "ask_file":
            if matched_item.path:
                new_slots["path"] = matched_item.path
            q = str(new_slots.get("query", "")).strip().lower()
            if not q or q in ("ini", "itu", "tadi", "barusan", "yang tadi", "terakhir"):
                new_slots["query"] = matched_item.title or ref_val

        return new_slots, matched_item.to_dict()


_COMMAND_VERBS = {
    # Indonesian verbs/starters
    "tutup", "tidur", "selesai", "diam", "undo", "batalin", "batalkan",
    "pilih", "buka", "pin", "sematkan", "tempel", "catat", "buat", "bikin",
    "tulis", "simpan", "tambah", "tambahkan", "tambahin", "cari", "carikan",
    "hapus", "buang", "ingatkan", "ingetin", "pasang", "lihat", "cek",
    "periksa", "snooze", "tunda", "undurkan", "ambil", "screenshot", "ss",
    "tangkap", "analisis", "ringkas", "tanya", "ketik", "ketikkan", "baca",
    "ocr", "scan", "pindai", "ekstrak", "monitor", "pantau", "jadwalkan",
    "putar", "putarkan", "mainkan", "stel", "jeda", "hentikan", "pause",
    "hitung", "format", "bandingkan", "naikkan", "turunkan", "matikan",
    "nyalakan", "atur", "kunci", "jalankan", "aktifkan", "mulai", "pulihkan",
    "indeks", "bantuan", "help",
    # English verbs/starters
    "close", "dismiss", "hide", "revert", "select", "open", "choose", "pick",
    "create", "take", "write", "save", "append", "add", "search", "find",
    "delete", "remove", "remind", "set", "list", "show", "check", "delay",
    "capture", "summarize", "inspect", "ask", "generate", "type", "autotype",
    "read", "extract", "decode", "watch", "fetch", "schedule", "play", "next",
    "previous", "stop", "calculate", "diff", "compute", "lock", "run",
    "execute", "start", "restore", "reindex",
}


class ChainedSplitter:
    """Split multi-step chained commands on 'terus/lalu/kemudian/sama/dan' preserving quotes & URLs."""

    _PROTECTED_RE = re.compile(r'("[^"]*"|\'[^\']*\'|https?://[^\s]+)')
    _STRONG_CONNECTOR_RE = re.compile(r"\b(?:and\s+then|terus|lalu|kemudian|then)\b", re.IGNORECASE)
    _SOFT_CONNECTOR_RE = re.compile(r"\b(?:sama|dan|and)\b", re.IGNORECASE)

    def split(self, text: str) -> list[str]:
        raw = text.strip()
        if not raw:
            return []

        placeholders: list[str] = []

        def _mask(match: re.Match[str]) -> str:
            idx = len(placeholders)
            placeholders.append(match.group(0))
            return f"__JARVIS_PROTECTED_{idx}__"

        masked = self._PROTECTED_RE.sub(_mask, raw)

        # First split on strong sequential connectors
        coarse_parts = [p.strip(" ,;") for p in self._STRONG_CONNECTOR_RE.split(masked) if p.strip(" ,;")]

        # Next split on 'dan' / 'sama' / 'and' only when RHS begins with a command verb
        final_masked: list[str] = []
        for part in coarse_parts:
            final_masked.extend(self._split_soft_connectors(part))

        # Restore protected literals
        restored: list[str] = []
        for seg in final_masked:
            out = seg
            for idx, orig in enumerate(placeholders):
                out = out.replace(f"__JARVIS_PROTECTED_{idx}__", orig)
            out = out.strip(" ,;")
            if out:
                restored.append(out)
        return restored

    def _split_soft_connectors(self, segment: str) -> list[str]:
        results: list[str] = []
        cursor = 0
        for m in self._SOFT_CONNECTOR_RE.finditer(segment):
            rhs = segment[m.end() :].strip(" ,;")
            if not rhs:
                continue
            first_word = rhs.split()[0].lower().strip(",.:;!?")
            if first_word in _COMMAND_VERBS:
                lhs = segment[cursor : m.start()].strip(" ,;")
                if lhs:
                    results.append(lhs)
                cursor = m.end()
        tail = segment[cursor:].strip(" ,;")
        if tail:
            results.append(tail)
        return results or [segment]
