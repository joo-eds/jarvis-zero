"""Proactive rule trigger engine (active_window, cpu_gt, ram_gt, battery_lt, idle_s, schedule_cron, clipboard_regex)."""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import psutil

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso

VALID_TRIGGER_TYPES = {
    "active_window",
    "cpu_gt",
    "ram_gt",
    "battery_lt",
    "idle_s",
    "schedule_cron",
    "clipboard_regex",
}


def _parse_iso_utc(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        clean = ts.strip()
        if clean.endswith("Z"):
            clean = clean[:-1] + "+00:00"
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _cron_field_matches(expr: str, value: int, min_val: int, max_val: int) -> bool:
    for part in expr.split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        if "/" in part:
            base, step_str = part.split("/", 1)
            step = max(1, int(step_str))
        else:
            base = part
        if base == "*":
            if (value - min_val) % step == 0:
                return True
        elif "-" in base:
            lo_s, hi_s = base.split("-", 1)
            lo, hi = int(lo_s), int(hi_s)
            if lo <= value <= hi and (value - lo) % step == 0:
                return True
        else:
            if int(base) == value:
                return True
    return False


def cron_matches(cron_expr: str, dt: datetime) -> bool:
    fields = cron_expr.strip().split()
    if len(fields) != 5:
        return False
    m_f, h_f, dom_f, mon_f, dow_f = fields
    # Python weekday(): Mon=0..Sun=6 -> cron dow: Sun=0..Sat=6 (also allow 7 for Sun)
    cron_dow = (dt.weekday() + 1) % 7
    try:
        ok = (
            _cron_field_matches(m_f, dt.minute, 0, 59)
            and _cron_field_matches(h_f, dt.hour, 0, 23)
            and _cron_field_matches(dom_f, dt.day, 1, 31)
            and _cron_field_matches(mon_f, dt.month, 1, 12)
            and (_cron_field_matches(dow_f, cron_dow, 0, 6) or (cron_dow == 0 and _cron_field_matches(dow_f, 7, 0, 7)))
        )
        return ok
    except ValueError:
        return False


def sample_os_state() -> dict[str, Any]:
    """Sample live OS telemetry cleanly (honest null when sensor missing)."""
    cpu = float(psutil.cpu_percent(interval=None))
    ram = float(psutil.virtual_memory().percent)
    batt_obj = psutil.sensors_battery()
    battery_pct = float(batt_obj.percent) if batt_obj is not None else None
    power_plugged = bool(batt_obj.power_plugged) if batt_obj is not None else None

    active_title = ""
    active_proc = ""
    idle_s = 0.0

    if sys.platform == "win32":
        try:
            import ctypes
            import win32gui  # type: ignore[import-not-found]
            import win32process  # type: ignore[import-not-found]

            hwnd = win32gui.GetForegroundWindow()
            if hwnd:
                active_title = str(win32gui.GetWindowText(hwnd) or "")
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                if pid:
                    try:
                        active_proc = psutil.Process(pid).name()
                    except Exception:
                        active_proc = ""

            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

            lii = LASTINPUTINFO()
            lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
            if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
                tick = ctypes.windll.kernel32.GetTickCount()
                idle_s = max(0.0, (tick - lii.dwTime) / 1000.0)
        except Exception:
            pass

    return {
        "cpu_percent": round(cpu, 2),
        "ram_percent": round(ram, 2),
        "battery_percent": battery_pct,
        "power_plugged": power_plugged,
        "active_window_title": active_title,
        "active_window_process": active_proc,
        "idle_seconds": round(idle_s, 2),
        "clipboard_text": "",
    }


def _evaluate_rule_condition(
    trigger_type: str,
    cfg: dict[str, Any],
    os_state: dict[str, Any],
    now_dt: datetime,
) -> bool:
    if trigger_type == "active_window":
        title = str(os_state.get("active_window_title", "") or "")
        proc = str(os_state.get("active_window_process", "") or "")
        want_proc = str(cfg.get("process", "") or "").strip().lower()
        want_title = str(cfg.get("title_contains") or cfg.get("pattern") or "").strip().lower()
        title_regex = str(cfg.get("title_regex", "") or "").strip()
        if not want_proc and not want_title and not title_regex:
            return False
        if want_proc and want_proc not in proc.lower():
            return False
        if want_title and want_title not in title.lower():
            return False
        if title_regex:
            try:
                if not re.search(title_regex, title, re.IGNORECASE):
                    return False
            except re.error:
                return False
        return True

    if trigger_type == "cpu_gt":
        val = os_state.get("cpu_percent")
        thresh = float(cfg.get("threshold", 85.0))
        return val is not None and float(val) > thresh

    if trigger_type == "ram_gt":
        val = os_state.get("ram_percent")
        thresh = float(cfg.get("threshold", 85.0))
        return val is not None and float(val) > thresh

    if trigger_type == "battery_lt":
        val = os_state.get("battery_percent")
        if val is None:
            return False
        if cfg.get("on_battery_only", False) and os_state.get("power_plugged") is True:
            return False
        thresh = float(cfg.get("threshold", 20.0))
        return float(val) < thresh

    if trigger_type == "idle_s":
        val = os_state.get("idle_seconds")
        thresh = float(cfg.get("threshold", 300.0))
        return val is not None and float(val) >= thresh

    if trigger_type == "schedule_cron":
        expr = str(cfg.get("cron", "")).strip()
        return bool(expr) and cron_matches(expr, now_dt)

    if trigger_type == "clipboard_regex":
        pattern = str(cfg.get("pattern", "") or cfg.get("regex", "")).strip()
        clip = str(os_state.get("clipboard_text", "") or "")
        if not pattern or not clip:
            return False
        try:
            return re.search(pattern, clip) is not None
        except re.error:
            return False

    return False


class TriggerEngine:
    """Declarative rule store and proactive trigger evaluator with cooldown tracking."""

    def __init__(
        self,
        db_path: Path,
        on_triggered: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.db_path = db_path
        self.on_triggered = on_triggered
        init_jarvis_db(self.db_path)

    def create_rule(
        self,
        name: str,
        trigger_type: str,
        trigger_config: dict[str, Any],
        action: dict[str, Any],
        cooldown_s: int = 60,
        enabled: bool = True,
    ) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Rule name cannot be empty")
        if trigger_type not in VALID_TRIGGER_TYPES:
            raise ValueError(f"Unsupported trigger_type '{trigger_type}'")
        if trigger_type == "clipboard_regex":
            pat = str(trigger_config.get("pattern") or trigger_config.get("regex") or "").strip()
            if pat:
                try:
                    re.compile(pat)
                except re.error as exc:
                    raise ValueError(f"Invalid clipboard_regex pattern: {exc}") from exc
        if trigger_type == "active_window":
            treg = str(trigger_config.get("title_regex") or "").strip()
            if treg:
                try:
                    re.compile(treg)
                except re.error as exc:
                    raise ValueError(f"Invalid title_regex pattern: {exc}") from exc
        cd = max(0, int(cooldown_s))

        conn = connect_jarvis_db(self.db_path)
        try:
            conn.execute(
                """
                INSERT INTO automation_rules (name, trigger_type, trigger_config_json, action_json, cooldown_s, enabled, last_fired_at)
                VALUES (?, ?, ?, ?, ?, ?, NULL)
                ON CONFLICT(name) DO UPDATE SET
                    trigger_type = excluded.trigger_type,
                    trigger_config_json = excluded.trigger_config_json,
                    action_json = excluded.action_json,
                    cooldown_s = excluded.cooldown_s,
                    enabled = excluded.enabled
                """,
                (
                    clean_name,
                    trigger_type,
                    json.dumps(trigger_config),
                    json.dumps(action),
                    cd,
                    1 if enabled else 0,
                ),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM automation_rules WHERE name = ?", (clean_name,)
            ).fetchone()
            return self._row_to_dict(row)
        finally:
            conn.close()

    def list_rules(self) -> list[dict[str, Any]]:
        conn = connect_jarvis_db(self.db_path)
        try:
            rows = conn.execute("SELECT * FROM automation_rules ORDER BY id ASC").fetchall()
            return [self._row_to_dict(r) for r in rows]
        finally:
            conn.close()

    def toggle_rule(self, rule_id: int | None = None, name: str | None = None, enabled: bool | None = None) -> dict[str, Any]:
        conn = connect_jarvis_db(self.db_path)
        try:
            if rule_id is not None:
                row = conn.execute("SELECT * FROM automation_rules WHERE id = ?", (int(rule_id),)).fetchone()
            elif name is not None:
                row = conn.execute("SELECT * FROM automation_rules WHERE name = ?", (name.strip(),)).fetchone()
            else:
                raise ValueError("Provide rule_id or name")
            if row is None:
                raise ValueError("Automation rule not found")
            new_val = (0 if int(row["enabled"]) else 1) if enabled is None else (1 if enabled else 0)
            conn.execute("UPDATE automation_rules SET enabled = ? WHERE id = ?", (new_val, row["id"]))
            conn.commit()
            updated = conn.execute("SELECT * FROM automation_rules WHERE id = ?", (row["id"],)).fetchone()
            return self._row_to_dict(updated)
        finally:
            conn.close()

    def delete_rule(self, rule_id: int | None = None, name: str | None = None) -> bool:
        conn = connect_jarvis_db(self.db_path)
        try:
            if rule_id is not None:
                cur = conn.execute("DELETE FROM automation_rules WHERE id = ?", (int(rule_id),))
            elif name is not None:
                cur = conn.execute("DELETE FROM automation_rules WHERE name = ?", (name.strip(),))
            else:
                raise ValueError("Provide rule_id or name")
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def evaluate_tick(
        self,
        os_state: dict[str, Any] | None = None,
        now_iso: str | None = None,
    ) -> list[dict[str, Any]]:
        state = os_state if os_state is not None else sample_os_state()
        now_dt = _parse_iso_utc(now_iso) or datetime.now(timezone.utc)
        now_str = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

        conn = connect_jarvis_db(self.db_path)
        triggered: list[dict[str, Any]] = []
        try:
            rows = conn.execute(
                "SELECT * FROM automation_rules WHERE enabled = 1 ORDER BY id ASC"
            ).fetchall()
            for r in rows:
                rule_id = int(r["id"])
                ttype = str(r["trigger_type"])
                tcfg = json.loads(r["trigger_config_json"])
                action = json.loads(r["action_json"])
                cooldown_s = int(r["cooldown_s"])
                last_dt = _parse_iso_utc(r["last_fired_at"])

                if last_dt is not None:
                    elapsed = (now_dt - last_dt).total_seconds()
                    if elapsed < cooldown_s:
                        continue
                    # Cron rules should not fire twice in the same minute even if cooldown_s < 60
                    if ttype == "schedule_cron" and last_dt.strftime("%Y-%m-%dT%H:%M") == now_dt.strftime("%Y-%m-%dT%H:%M"):
                        continue

                if _evaluate_rule_condition(ttype, tcfg, state, now_dt):
                    conn.execute(
                        "UPDATE automation_rules SET last_fired_at = ? WHERE id = ?",
                        (now_str, rule_id),
                    )
                    evt = {
                        "rule_id": rule_id,
                        "name": str(r["name"]),
                        "trigger_type": ttype,
                        "action": action,
                        "fired_at": now_str,
                    }
                    triggered.append(evt)
            conn.commit()
        finally:
            conn.close()

        if self.on_triggered is not None:
            for evt in triggered:
                self.on_triggered(evt)
        return triggered

    @staticmethod
    def _row_to_dict(row: Any) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "trigger_type": str(row["trigger_type"]),
            "trigger_config": json.loads(row["trigger_config_json"]),
            "action": json.loads(row["action_json"]),
            "cooldown_s": int(row["cooldown_s"]),
            "enabled": bool(row["enabled"]),
            "last_fired_at": row["last_fired_at"],
        }
