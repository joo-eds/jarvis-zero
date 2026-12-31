"""Focus Shield & Pomodoro state machine (idle -> focus -> short_break -> long_break)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso


class FocusManager:
    """Pomodoro timer + Focus Shield distraction tracker persisted to focus_sessions."""

    def __init__(
        self,
        db_path: Path,
        on_tick: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.db_path = db_path
        self.on_tick = on_tick
        init_jarvis_db(self.db_path)

        self.state: str = "idle"  # idle | focus | short_break | long_break
        self.paused: bool = False
        self.focus_min: int = 25
        self.short_break_min: int = 5
        self.long_break_min: int = 15
        self.cycles_before_long_break: int = 4
        self.completed_focus_cycles: int = 0
        self.shield_enabled: bool = True
        self.blocked_apps: list[str] = []

        self.planned_s: int = 0
        self.remaining_s: int = 0
        self.actual_s: int = 0
        self.distractions: int = 0
        self.session_id: int | None = None

    def _emit_tick(self, event: str = "tick") -> dict[str, Any]:
        snap = self.status()
        snap["event"] = event
        if self.on_tick is not None:
            self.on_tick(snap)
        return snap

    def _open_session(self, mode: str, planned_min: int) -> int:
        conn = connect_jarvis_db(self.db_path)
        try:
            cur = conn.execute(
                """
                INSERT INTO focus_sessions (mode, planned_min, actual_s, distractions, started_at, ended_at, status)
                VALUES (?, ?, 0, 0, ?, NULL, 'active')
                """,
                (mode, int(planned_min), utc_now_iso()),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def _update_session(self, session_id: int, status: str | None = None, ended: bool = False) -> None:
        conn = connect_jarvis_db(self.db_path)
        try:
            if status and ended:
                conn.execute(
                    """
                    UPDATE focus_sessions
                    SET actual_s = ?, distractions = ?, ended_at = ?, status = ?
                    WHERE id = ?
                    """,
                    (self.actual_s, self.distractions, utc_now_iso(), status, session_id),
                )
            elif status:
                conn.execute(
                    """
                    UPDATE focus_sessions
                    SET actual_s = ?, distractions = ?, status = ?
                    WHERE id = ?
                    """,
                    (self.actual_s, self.distractions, status, session_id),
                )
            else:
                conn.execute(
                    "UPDATE focus_sessions SET actual_s = ?, distractions = ? WHERE id = ?",
                    (self.actual_s, self.distractions, session_id),
                )
            conn.commit()
        finally:
            conn.close()

    def start(
        self,
        focus_min: int = 25,
        break_min: int = 5,
        long_break_min: int = 15,
        mode: str = "focus",
        shield_enabled: bool = True,
        blocked_apps: list[str] | None = None,
    ) -> dict[str, Any]:
        if mode not in ("focus", "short_break", "long_break"):
            raise ValueError(f"Invalid focus mode '{mode}'")

        # Close any previously running session cleanly as cancelled.
        if self.session_id is not None and self.state != "idle":
            self._update_session(self.session_id, status="cancelled", ended=True)

        self.focus_min = max(1, int(focus_min))
        self.short_break_min = max(1, int(break_min))
        self.long_break_min = max(1, int(long_break_min))
        self.shield_enabled = bool(shield_enabled)
        self.blocked_apps = [str(a).strip().lower() for a in (blocked_apps or []) if str(a).strip()]

        duration_min = (
            self.focus_min
            if mode == "focus"
            else (self.short_break_min if mode == "short_break" else self.long_break_min)
        )
        self.state = mode
        self.paused = False
        self.planned_s = duration_min * 60
        self.remaining_s = self.planned_s
        self.actual_s = 0
        self.distractions = 0
        self.session_id = self._open_session(mode, duration_min)
        return self._emit_tick(event="started")

    def pause(self) -> dict[str, Any]:
        if self.state == "idle":
            return self.status()
        self.paused = not self.paused
        if self.session_id is not None:
            self._update_session(self.session_id, status="paused" if self.paused else "active")
        return self._emit_tick(event="paused" if self.paused else "resumed")

    def resume(self) -> dict[str, Any]:
        if self.state == "idle":
            return self.status()
        self.paused = False
        if self.session_id is not None:
            self._update_session(self.session_id, status="active")
        return self._emit_tick(event="resumed")

    def stop(self, completed: bool = False) -> dict[str, Any]:
        if self.session_id is not None and self.state != "idle":
            self._update_session(
                self.session_id,
                status="completed" if completed else "cancelled",
                ended=True,
            )
        self.state = "idle"
        self.paused = False
        self.planned_s = 0
        self.remaining_s = 0
        self.session_id = None
        return self._emit_tick(event="stopped")

    def record_distraction(self, app_or_reason: str = "") -> dict[str, Any]:
        if self.state == "focus" and not self.paused:
            self.distractions += 1
            if self.session_id is not None:
                self._update_session(self.session_id)
        snap = self._emit_tick(event="distraction")
        snap["distraction_source"] = app_or_reason
        return snap

    def tick(
        self,
        elapsed_s: int = 1,
        active_window_title: str = "",
        active_process: str = "",
        auto_advance: bool = True,
    ) -> dict[str, Any]:
        if self.state == "idle" or self.paused:
            return self.status()

        step = max(1, int(elapsed_s))
        self.actual_s += step
        self.remaining_s = max(0, self.remaining_s - step)

        # Check Focus Shield distraction during active focus mode
        if self.state == "focus" and self.shield_enabled and self.blocked_apps:
            probe = f"{active_process} {active_window_title}".lower()
            if any(b in probe for b in self.blocked_apps):
                self.distractions += 1

        if self.remaining_s > 0:
            if self.session_id is not None:
                self._update_session(self.session_id)
            return self._emit_tick(event="tick")

        # Current phase completed
        if self.session_id is not None:
            self._update_session(self.session_id, status="completed", ended=True)

        if not auto_advance:
            self.state = "idle"
            self.session_id = None
            return self._emit_tick(event="phase_completed")

        if self.state == "focus":
            self.completed_focus_cycles += 1
            if self.completed_focus_cycles % self.cycles_before_long_break == 0:
                next_mode = "long_break"
                next_min = self.long_break_min
            else:
                next_mode = "short_break"
                next_min = self.short_break_min
        else:
            next_mode = "focus"
            next_min = self.focus_min

        self.state = next_mode
        self.planned_s = next_min * 60
        self.remaining_s = self.planned_s
        self.actual_s = 0
        self.distractions = 0
        self.session_id = self._open_session(next_mode, next_min)
        return self._emit_tick(event="phase_transition")

    def status(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "paused": self.paused,
            "shield_enabled": self.shield_enabled,
            "mute_non_critical_toasts": self.state == "focus" and self.shield_enabled and not self.paused,
            "planned_s": self.planned_s,
            "remaining_s": self.remaining_s,
            "actual_s": self.actual_s,
            "distractions": self.distractions,
            "completed_focus_cycles": self.completed_focus_cycles,
            "session_id": self.session_id,
        }

    def list_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        conn = connect_jarvis_db(self.db_path)
        try:
            rows = conn.execute(
                "SELECT * FROM focus_sessions ORDER BY id DESC LIMIT ?", (max(1, int(limit)),)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
