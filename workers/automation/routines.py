"""Simple v2 Routine & Recipe Manager (presets, vertical steps, natural-language parser)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso

BUILTIN_PRESETS: list[dict[str, Any]] = [
    {
        "id": "preset-work",
        "name": "Mode Kerja",
        "trigger_phrase": "mode kerja",
        "trigger_type": "voice",
        "icon": "laptop",
        "description": "Buka VS Code, atur volume tenang, dan mulai fokus 25 menit.",
        "steps": [
            {"type": "open_app", "value": "vscode", "label": "Buka VS Code"},
            {"type": "set_volume", "value": 35, "label": "Atur volume ke 35%"},
            {"type": "start_focus", "value": 25, "label": "Mulai fokus 25 menit"},
        ],
    },
    {
        "id": "preset-study",
        "name": "Mode Belajar & Fokus",
        "trigger_phrase": "mode belajar",
        "trigger_type": "voice",
        "icon": "clock",
        "description": "Redupkan notifikasi dengan Focus Shield 45 menit dan volume pelan.",
        "steps": [
            {"type": "set_volume", "value": 20, "label": "Atur volume ke 20%"},
            {"type": "start_focus", "value": 45, "label": "Mulai fokus 45 menit"},
            {"type": "notify", "value": "Waktunya fokus belajar!", "label": "Tampilkan pengingat fokus"},
        ],
    },
    {
        "id": "preset-present",
        "name": "Mode Presentasi",
        "trigger_phrase": "mode presentasi",
        "trigger_type": "voice",
        "icon": "eye",
        "description": "Rapikan layar dan bisukan suara sistem sementara.",
        "steps": [
            {"type": "set_volume", "value": 0, "label": "Bisukan volume sistem"},
            {"type": "run_command", "value": "minimize semua jendela", "label": "Rapikan layar desktop"},
            {"type": "notify", "value": "Mode Presentasi aktif — layar bersih.", "label": "Notifikasi siap presentasi"},
        ],
    },
    {
        "id": "preset-break",
        "name": "Mode Istirahat",
        "trigger_phrase": "mode istirahat",
        "trigger_type": "voice",
        "icon": "sparkles",
        "description": "Hentikan sesi fokus, naikkan kecerahan nyaman, dan istirahat 10 menit.",
        "steps": [
            {"type": "run_command", "value": "set timer 10 menit", "label": "Pasang timer istirahat 10 menit"},
            {"type": "set_volume", "value": 50, "label": "Atur volume santai 50%"},
            {"type": "notify", "value": "Saatnya peregangan & minum air.", "label": "Pengingat istirahat"},
        ],
    },
]


def _step_label(step: dict[str, Any]) -> str:
    if step.get("label"):
        return str(step["label"])
    stype = str(step.get("type") or "")
    val = step.get("value")
    if stype == "open_app":
        return f"Buka {val}"
    if stype == "set_volume":
        return f"Atur volume ke {val}%"
    if stype == "start_focus":
        return f"Mulai fokus {val} menit"
    if stype == "open_url":
        return f"Buka link {val}"
    if stype == "create_note":
        return f"Catat: {val}"
    if stype == "notify":
        return f"Pesan: {val}"
    if stype == "delay":
        return f"Jeda {val} detik"
    return f"Jalankan: {val}"


def parse_routine_from_text(text: str) -> dict[str, Any]:
    """Turn natural ID/EN sentence into a structured Routine definition (Zero-LLM)."""
    raw = text.strip()
    lower = raw.lower()
    name = "Routine Baru"
    trigger_phrase = "routine baru"
    body = raw

    m_when = re.search(
        r"(?:kalau|jika)\s+(?:aku|saya|gue)\s+bilang\s+(.+?)(?:,| lalu | terus | kemudian | maka |(?=\s+(?:buka|atur|mulai|buat|set|nyalakan|matikan|volume|fokus)\b))(.*)$",
        lower,
    )
    if m_when:
        trigger_phrase = m_when.group(1).strip(" ,.")
        name = trigger_phrase.title()
        body = m_when.group(2).strip(" ,.")
    else:
        m_named = re.search(r"buat\s+(?:routine|rutinitas)\s+(.+?)(?:,| lalu | terus | kemudian |(?=\s+(?:buka|atur|mulai|set|volume|fokus)\b))(.*)$", lower)
        if m_named:
            trigger_phrase = m_named.group(1).strip(" ,.")
            name = trigger_phrase.title()
            body = m_named.group(2).strip(" ,.")

    segments = [s.strip() for s in re.split(r"(?:,|\b(?:terus|lalu|kemudian|dan|then|and)\b)+", body, flags=re.I) if s.strip()]
    steps: list[dict[str, Any]] = []
    for seg in segments:
        sl = seg.lower()
        m_vol = re.search(r"(?:volume|suara)\s*(?:ke\s*)?(\d{1,3})", sl)
        m_foc = re.search(r"(?:fokus|focus|pomodoro)(?:\s+(\d{1,3}))?", sl)
        m_url = re.search(r"(https?://\S+)", seg, re.I)
        m_app = re.search(r"\b(?:buka|open|launch)\s+([a-zA-Z0-9._ -]{2,28})", sl)
        m_note = re.search(r"\b(?:catat|buat\s+catatan|note)\s+(.+)", seg, re.I)

        if m_vol:
            val = max(0, min(100, int(m_vol.group(1))))
            steps.append({"type": "set_volume", "value": val, "label": f"Atur volume ke {val}%"})
        elif m_foc:
            mins = max(1, min(120, int(m_foc.group(1) or 25)))
            steps.append({"type": "start_focus", "value": mins, "label": f"Mulai fokus {mins} menit"})
        elif m_url:
            url = m_url.group(1)
            steps.append({"type": "open_url", "value": url, "label": f"Buka {url}"})
        elif m_note:
            note_txt = m_note.group(1).strip()
            steps.append({"type": "create_note", "value": note_txt, "label": f"Catat: {note_txt}"})
        elif m_app:
            app_name = m_app.group(1).strip()
            steps.append({"type": "open_app", "value": app_name, "label": f"Buka {app_name}"})
        else:
            steps.append({"type": "run_command", "value": seg, "label": seg})

    return {
        "name": name,
        "trigger_phrase": trigger_phrase,
        "trigger_type": "voice",
        "trigger_config": {},
        "icon": "zap",
        "steps": steps,
        "enabled": True,
    }


class RoutineManager:
    """SQLite-backed manager for simple, human-readable v2 Routines."""

    def __init__(
        self,
        db_path: Path,
        on_notify: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self._on_notify = on_notify
        init_jarvis_db(self.db_path)

    def presets(self) -> list[dict[str, Any]]:
        return [dict(p) for p in BUILTIN_PRESETS]

    def _row_to_dict(self, row: Any) -> dict[str, Any]:
        try:
            steps = json.loads(row["steps_json"] or "[]")
        except Exception:  # noqa: BLE001
            steps = []
        try:
            tcfg = json.loads(row["trigger_config_json"] or "{}")
        except Exception:  # noqa: BLE001
            tcfg = {}
        clean_steps = [{**s, "label": _step_label(s)} for s in steps if isinstance(s, dict)]
        return {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "trigger_phrase": str(row["trigger_phrase"]),
            "trigger_type": str(row["trigger_type"]),
            "trigger_config": tcfg,
            "steps": clean_steps,
            "icon": str(row["icon"]),
            "enabled": bool(row["enabled"]),
            "last_run_at": row["last_run_at"],
            "last_run_summary": row["last_run_summary"],
            "created_at": str(row["created_at"]),
        }

    def list_routines(self) -> list[dict[str, Any]]:
        conn = connect_jarvis_db(self.db_path)
        try:
            rows = conn.execute("SELECT * FROM routines ORDER BY id DESC").fetchall()
            return [self._row_to_dict(r) for r in rows]
        finally:
            conn.close()

    def save_routine(self, data: dict[str, Any]) -> dict[str, Any]:
        name = str(data.get("name") or "").strip()
        if not name:
            raise ValueError("Nama routine wajib diisi.")
        trigger_phrase = str(data.get("trigger_phrase") or name).strip().lower()
        trigger_type = str(data.get("trigger_type") or "voice").strip()
        trigger_config = data.get("trigger_config") if isinstance(data.get("trigger_config"), dict) else {}
        raw_steps = list(data.get("steps") or [])
        clean_steps = [
            {
                "type": str(s.get("type") or "run_command"),
                "value": s.get("value", ""),
                "label": _step_label(s),
            }
            for s in raw_steps
            if isinstance(s, dict)
        ]
        if not clean_steps:
            raise ValueError("Routine minimal memiliki 1 langkah.")
        icon = str(data.get("icon") or "zap").strip()
        enabled = 1 if data.get("enabled", True) else 0

        conn = connect_jarvis_db(self.db_path)
        try:
            conn.execute(
                """
                INSERT INTO routines (name, trigger_phrase, trigger_type, trigger_config_json, steps_json, icon, enabled, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    trigger_phrase = excluded.trigger_phrase,
                    trigger_type = excluded.trigger_type,
                    trigger_config_json = excluded.trigger_config_json,
                    steps_json = excluded.steps_json,
                    icon = excluded.icon,
                    enabled = excluded.enabled
                """,
                (
                    name,
                    trigger_phrase,
                    trigger_type,
                    json.dumps(trigger_config),
                    json.dumps(clean_steps),
                    icon,
                    enabled,
                    utc_now_iso(),
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM routines WHERE name = ?", (name,)).fetchone()
            return self._row_to_dict(row)
        finally:
            conn.close()

    def toggle_routine(self, routine_id: int, enabled: bool) -> dict[str, Any]:
        conn = connect_jarvis_db(self.db_path)
        try:
            conn.execute("UPDATE routines SET enabled = ? WHERE id = ?", (1 if enabled else 0, int(routine_id)))
            conn.commit()
            row = conn.execute("SELECT * FROM routines WHERE id = ?", (int(routine_id),)).fetchone()
            if row is None:
                raise ValueError(f"Routine {routine_id} tidak ditemukan.")
            return self._row_to_dict(row)
        finally:
            conn.close()

    def delete_routine(self, routine_id: int) -> bool:
        conn = connect_jarvis_db(self.db_path)
        try:
            cur = conn.execute("DELETE FROM routines WHERE id = ?", (int(routine_id),))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def find_routine(self, *, routine_id: int | None = None, name_or_phrase: str | None = None) -> dict[str, Any] | None:
        if routine_id is not None:
            conn = connect_jarvis_db(self.db_path)
            try:
                row = conn.execute("SELECT * FROM routines WHERE id = ?", (int(routine_id),)).fetchone()
                if row:
                    return self._row_to_dict(row)
            finally:
                conn.close()
        if name_or_phrase:
            needle = name_or_phrase.strip().lower()
            for r in self.list_routines():
                if r["name"].lower() == needle or r["trigger_phrase"].lower() == needle or needle in r["name"].lower() or (r["trigger_phrase"] and r["trigger_phrase"].lower() in needle):
                    return r
            # Match built-in preset directly if not yet saved
            for p in BUILTIN_PRESETS:
                if p["name"].lower() == needle or p["trigger_phrase"].lower() == needle or p["trigger_phrase"].lower() in needle:
                    return {**p, "id": None, "enabled": True}
        return None

    def mark_run(self, routine_id: int | None, summary: str) -> None:
        if routine_id is None:
            return
        conn = connect_jarvis_db(self.db_path)
        try:
            conn.execute(
                "UPDATE routines SET last_run_at = ?, last_run_summary = ? WHERE id = ?",
                (utc_now_iso(), summary, int(routine_id)),
            )
            conn.commit()
        finally:
            conn.close()

    def run_routine(
        self,
        *,
        routine_id: int | None = None,
        name_or_phrase: str | None = None,
        step_executor: Callable[[dict[str, Any]], Any] | None = None,
    ) -> dict[str, Any]:
        routine = self.find_routine(routine_id=routine_id, name_or_phrase=name_or_phrase)
        if routine is None:
            raise ValueError(f"Routine '{name_or_phrase or routine_id}' tidak ditemukan.")

        steps = list(routine.get("steps") or [])
        executed: list[dict[str, Any]] = []
        ok_count = 0
        for step in steps:
            if step_executor is not None:
                try:
                    res = step_executor(step)
                    executed.append({"step": step, "ok": True, "result": res})
                    ok_count += 1
                except Exception as exc:  # noqa: BLE001
                    executed.append({"step": step, "ok": False, "error": str(exc)})
            else:
                executed.append({"step": step, "ok": True})
                ok_count += 1

        summary = f"{routine['name']} dijalankan — {ok_count} aksi berhasil."
        self.mark_run(routine.get("id"), summary)
        if self._on_notify is not None:
            self._on_notify({"name": routine["name"], "summary": summary, "steps": executed})
        return {
            "routine": routine,
            "summary": summary,
            "steps_executed": executed,
            "ok_count": ok_count,
            "total": len(steps),
        }
