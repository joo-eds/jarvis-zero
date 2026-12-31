"""Executable productivity worker (Phase 3 + dynamic Phase 4 extension)."""

from __future__ import annotations

import importlib
import os
import threading
import time
from typing import Any

from workers.common.db_schema import init_jarvis_db
from workers.common.paths import resolve_paths
from workers.common.rpc import JsonRpcServer, log_stderr
from workers.productivity.p3_handlers import ProductivityState, create_p3_state, register_p3_handlers


class ProductivityWorker:
    def __init__(self, headless: bool | None = None) -> None:
        self.paths = resolve_paths()
        init_jarvis_db(self.paths.jarvis_db)
        if headless is None:
            headless = os.environ.get("JARVIS_PRODUCTIVITY_HEADLESS", "") == "1"
        self.headless = headless

        self.rpc = JsonRpcServer(worker_name="productivity")
        self.state: ProductivityState = create_p3_state(self.paths, headless=self.headless)
        self._bg_threads: list[threading.Thread] = []
        self._p4_handles: dict[str, Any] = {}

        self.rpc.register("ping", self._handle_ping)
        register_p3_handlers(self.rpc, self.state)

        # Dynamically load Phase 4 handlers if present (M3)
        try:
            p4_mod = importlib.import_module("workers.productivity.p4_handlers")
            res: Any = None
            if hasattr(p4_mod, "register_handlers"):
                res = p4_mod.register_handlers(self.rpc, self.state)
            elif hasattr(p4_mod, "register_p4_handlers"):
                res = p4_mod.register_p4_handlers(self.rpc, self.state)
            if isinstance(res, dict):
                self._p4_handles = res
            log_stderr("Loaded Phase 4 handlers", worker="productivity")
        except ImportError:
            pass
        except Exception as exc:  # noqa: BLE001
            log_stderr(f"Failed to load p4_handlers: {exc}", worker="productivity")

    def _handle_ping(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "ok",
            "worker": "productivity",
            "headless": self.headless,
            "timestamp": time.time(),
        }

    def _reminder_ticker_loop(self) -> None:
        while not self.rpc.stop_event.is_set():
            try:
                due_items = self.state.reminders.check_due()
                for item in due_items:
                    self.rpc.notify("reminder.due", item)
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"Reminder ticker error: {exc}", worker="productivity")
            if self.rpc.stop_event.wait(timeout=1.0):
                break

    def _clipboard_watcher_loop(self) -> None:
        poll_ms = int(os.environ.get("JARVIS_CLIPBOARD_POLL_MS", "600"))
        interval_s = max(0.2, min(5.0, poll_ms / 1000.0))
        while not self.rpc.stop_event.is_set():
            try:
                if not self.headless and os.environ.get("JARVIS_CLIPBOARD_DISABLED", "") != "1":
                    item = self.state.clipboard.poll_once()
                    if item and item.get("stored"):
                        self.rpc.notify("clipboard.added", item)
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"Clipboard watcher error: {exc}", worker="productivity")
            if self.rpc.stop_event.wait(timeout=interval_s):
                break

    def _timer_ticker_loop(self) -> None:
        had_active = False
        while not self.rpc.stop_event.is_set():
            try:
                wc = self._p4_handles.get("win_controls")
                if wc is not None and hasattr(wc, "timer_status"):
                    active = [t for t in wc.timer_status() if t.get("status") == "running"]
                    if active or had_active:
                        self.rpc.notify("win.timer_tick", {"timers": active})
                        had_active = bool(active)
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"Timer ticker error: {exc}", worker="productivity")
            if self.rpc.stop_event.wait(timeout=1.0):
                break

    def start_background_threads(self) -> None:
        if self._bg_threads:
            return
        t_rem = threading.Thread(
            target=self._reminder_ticker_loop,
            name="productivity-reminders",
            daemon=True,
        )
        t_clip = threading.Thread(
            target=self._clipboard_watcher_loop,
            name="productivity-clipboard",
            daemon=True,
        )
        t_tmr = threading.Thread(
            target=self._timer_ticker_loop,
            name="productivity-timers",
            daemon=True,
        )
        t_rem.start()
        t_clip.start()
        t_tmr.start()
        self._bg_threads = [t_rem, t_clip, t_tmr]

    def stop_background_threads(self, timeout_s: float = 0.09) -> None:
        self.rpc.request_stop()
        win_controls = self._p4_handles.get("win_controls")
        if win_controls is not None and hasattr(win_controls, "stop"):
            try:
                win_controls.stop()
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"Error stopping win_controls: {exc}", worker="productivity")
        for t in self._bg_threads:
            t.join(timeout=timeout_s)
        self._bg_threads.clear()

    def run(self) -> None:
        self.start_background_threads()
        try:
            self.rpc.serve_forever()
        finally:
            self.stop_background_threads()
            log_stderr("Worker shut down cleanly", worker="productivity")


def main() -> None:
    worker = ProductivityWorker()
    worker.run()


if __name__ == "__main__":
    main()
