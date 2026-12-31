"""Persistent SQLite-backed reminder scheduler with recurrence and reboot catch-up."""

from __future__ import annotations

import calendar
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso

_WEEKDAY_MAP = {
    "MON": 0,
    "TUE": 1,
    "WED": 2,
    "THU": 3,
    "FRI": 4,
    "SAT": 5,
    "SUN": 6,
}

_INTERVAL_RE = re.compile(r"^INTERVAL:(\d+)([mhd])$", re.IGNORECASE)


def format_iso_utc(dt: datetime) -> str:
    """Format a datetime as canonical UTC ISO-8601 (YYYY-MM-DDTHH:MM:SSZ)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso_utc(value: str | datetime) -> datetime:
    """Parse an ISO-8601 string or datetime into a timezone-aware UTC datetime."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    raw = str(value).strip()
    if not raw:
        raise ValueError("Empty timestamp")
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt


def normalize_due_at(value: str | datetime) -> str:
    return format_iso_utc(parse_iso_utc(value))


def compute_next_recurrence(due_at: str | datetime, rule: str, after: datetime | None = None) -> str | None:
    """Compute the next canonical UTC ISO-8601 occurrence for a recurrence rule.

    Supported rules:
    - DAILY
    - WEEKLY:MON (or comma-separated days e.g. WEEKLY:MON,WED,FRI)
    - INTERVAL:Nm / INTERVAL:Nh / INTERVAL:Nd (e.g. INTERVAL:15m)
    """
    if not rule:
        return None
    norm_rule = rule.strip().upper()
    base_dt = parse_iso_utc(due_at)
    ref_dt = parse_iso_utc(after) if after is not None else base_dt

    if norm_rule == "DAILY":
        nxt = base_dt + timedelta(days=1)
        while nxt <= ref_dt:
            nxt += timedelta(days=1)
        return format_iso_utc(nxt)

    if norm_rule.startswith("WEEKLY:"):
        days_part = norm_rule.split(":", 1)[1].strip()
        target_days = sorted({_WEEKDAY_MAP[d.strip()] for d in days_part.split(",") if d.strip() in _WEEKDAY_MAP})
        if not target_days:
            raise ValueError(f"Invalid WEEKLY recurrence rule: {rule}")
        candidate = base_dt + timedelta(days=1)
        for _ in range(3660):
            if candidate.weekday() in target_days and candidate > ref_dt:
                return format_iso_utc(candidate)
            candidate += timedelta(days=1)
        raise ValueError(f"Could not resolve next WEEKLY occurrence for: {rule}")

    match = _INTERVAL_RE.match(norm_rule)
    if match:
        amount = int(match.group(1))
        unit = match.group(2).lower()
        if amount <= 0:
            raise ValueError(f"Interval amount must be positive: {rule}")
        if unit == "m":
            delta = timedelta(minutes=amount)
        elif unit == "h":
            delta = timedelta(hours=amount)
        else:
            delta = timedelta(days=amount)
        nxt = base_dt + delta
        while nxt <= ref_dt:
            nxt += delta
        return format_iso_utc(nxt)

    # Fallback monthly support if ever passed
    if norm_rule == "MONTHLY":
        year = base_dt.year
        month = base_dt.month + 1
        if month > 12:
            month = 1
            year += 1
        day = min(base_dt.day, calendar.monthrange(year, month)[1])
        nxt = base_dt.replace(year=year, month=month, day=day)
        while nxt <= ref_dt:
            month += 1
            if month > 12:
                month = 1
                year += 1
            day = min(base_dt.day, calendar.monthrange(year, month)[1])
            nxt = nxt.replace(year=year, month=month, day=day)
        return format_iso_utc(nxt)

    raise ValueError(f"Unsupported recurrence rule: {rule}")


def _row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "message": row["message"],
        "due_at": row["due_at"],
        "recurrence_rule": row["recurrence_rule"],
        "status": row["status"],
        "linked_path": row["linked_path"],
        "created_at": row["created_at"],
    }


class ReminderManager:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        init_jarvis_db(self.db_path)

    def _connect(self):
        return connect_jarvis_db(self.db_path)

    def create(
        self,
        message: str,
        due_at: str | datetime,
        recurrence_rule: str | None = None,
        linked_path: str | None = None,
    ) -> dict[str, Any]:
        clean_msg = message.strip()
        if not clean_msg:
            raise ValueError("Reminder message cannot be empty")
        due_iso = normalize_due_at(due_at)
        rule = recurrence_rule.strip().upper() if recurrence_rule else None
        if rule:
            # Validate rule early
            compute_next_recurrence(due_iso, rule)
        created_at = utc_now_iso()

        conn = self._connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO reminders (message, due_at, recurrence_rule, status, linked_path, created_at)
                VALUES (?, ?, ?, 'pending', ?, ?)
                """,
                (clean_msg, due_iso, rule, linked_path, created_at),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (cur.lastrowid,)).fetchone()
            item = _row_to_dict(row)
            item["undo_state"] = {
                "worker": "productivity",
                "method": "reminder.delete",
                "params": {"id": item["id"]},
            }
            return item
        finally:
            conn.close()

    def get(self, reminder_id: int) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
            return _row_to_dict(row) if row is not None else None
        finally:
            conn.close()

    def list_reminders(self, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            if status:
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = ? ORDER BY due_at ASC, id ASC LIMIT ?",
                    (status, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM reminders ORDER BY due_at ASC, id ASC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [_row_to_dict(r) for r in rows]
        finally:
            conn.close()

    def check_due(
        self,
        now: str | datetime | None = None,
        overdue_grace_s: float = 5.0,
    ) -> list[dict[str, Any]]:
        """Check for pending reminders due at or before `now`.

        Overdue reminders (past due by > overdue_grace_s) are marked 'missed'
        for reboot/sleep catch-up; just-due reminders are marked 'fired'.
        Recurring reminders automatically schedule their next future occurrence.
        """
        now_dt = parse_iso_utc(now) if now is not None else datetime.now(timezone.utc)
        now_iso = format_iso_utc(now_dt)

        conn = self._connect()
        triggered: list[dict[str, Any]] = []
        try:
            rows = conn.execute(
                "SELECT * FROM reminders WHERE status = 'pending' AND due_at <= ? ORDER BY due_at ASC, id ASC",
                (now_iso,),
            ).fetchall()

            for row in rows:
                due_dt = parse_iso_utc(row["due_at"])
                overdue_s = (now_dt - due_dt).total_seconds()
                is_missed = overdue_s > float(overdue_grace_s)
                new_status = "missed" if is_missed else "fired"

                conn.execute(
                    "UPDATE reminders SET status = ? WHERE id = ?",
                    (new_status, row["id"]),
                )

                next_occurrence: dict[str, Any] | None = None
                rule = row["recurrence_rule"]
                if rule:
                    next_due_iso = compute_next_recurrence(due_dt, rule, after=now_dt)
                    if next_due_iso:
                        cur = conn.execute(
                            """
                            INSERT INTO reminders (message, due_at, recurrence_rule, status, linked_path, created_at)
                            VALUES (?, ?, ?, 'pending', ?, ?)
                            """,
                            (row["message"], next_due_iso, rule, row["linked_path"], utc_now_iso()),
                        )
                        next_row = conn.execute("SELECT * FROM reminders WHERE id = ?", (cur.lastrowid,)).fetchone()
                        if next_row is not None:
                            next_occurrence = _row_to_dict(next_row)

                updated_row = conn.execute("SELECT * FROM reminders WHERE id = ?", (row["id"],)).fetchone()
                item = _row_to_dict(updated_row)
                item["missed"] = is_missed
                item["overdue_seconds"] = max(0, int(overdue_s))
                if next_occurrence is not None:
                    item["next_occurrence"] = next_occurrence
                triggered.append(item)

            conn.commit()
            return triggered
        finally:
            conn.close()

    def snooze(
        self,
        reminder_id: int,
        minutes: int = 5,
        now: str | datetime | None = None,
    ) -> dict[str, Any]:
        mins = int(minutes)
        if mins <= 0:
            raise ValueError("Snooze minutes must be positive")
        ref_dt = parse_iso_utc(now) if now is not None else datetime.now(timezone.utc)
        new_due = format_iso_utc(ref_dt + timedelta(minutes=mins))

        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
            if row is None:
                raise KeyError(f"Reminder {reminder_id} not found")
            conn.execute(
                "UPDATE reminders SET due_at = ?, status = 'pending' WHERE id = ?",
                (new_due, int(reminder_id)),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
            return _row_to_dict(updated)
        finally:
            conn.close()

    def complete(self, reminder_id: int) -> dict[str, Any]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
            if row is None:
                raise KeyError(f"Reminder {reminder_id} not found")
            prev_status = row["status"]
            conn.execute("UPDATE reminders SET status = 'completed' WHERE id = ?", (int(reminder_id),))
            conn.commit()
            updated = conn.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
            item = _row_to_dict(updated)
            item["undo_state"] = {
                "worker": "productivity",
                "method": "reminder.restore_status",
                "params": {"id": item["id"], "status": prev_status},
            }
            return item
        finally:
            conn.close()

    def restore_status(self, reminder_id: int, status: str) -> dict[str, Any]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
            if row is None:
                raise KeyError(f"Reminder {reminder_id} not found")
            conn.execute("UPDATE reminders SET status = ? WHERE id = ?", (status, int(reminder_id)))
            conn.commit()
            updated = conn.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
            return _row_to_dict(updated)
        finally:
            conn.close()

    def delete(self, reminder_id: int) -> dict[str, Any]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (int(reminder_id),)).fetchone()
            if row is None:
                raise KeyError(f"Reminder {reminder_id} not found")
            snapshot = _row_to_dict(row)
            conn.execute("DELETE FROM reminders WHERE id = ?", (int(reminder_id),))
            conn.commit()
            return {
                "deleted": True,
                "id": snapshot["id"],
                "reminder": snapshot,
                "undo_state": {
                    "worker": "productivity",
                    "method": "reminder.restore",
                    "params": {"snapshot": snapshot},
                },
            }
        finally:
            conn.close()

    def restore(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO reminders (id, message, due_at, recurrence_rule, status, linked_path, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(snapshot["id"]),
                    snapshot["message"],
                    snapshot["due_at"],
                    snapshot.get("recurrence_rule"),
                    snapshot.get("status", "pending"),
                    snapshot.get("linked_path"),
                    snapshot.get("created_at", utc_now_iso()),
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (int(snapshot["id"]),)).fetchone()
            return _row_to_dict(row)
        finally:
            conn.close()
