"""Phase 6 Automation & Focus Studio sidecar worker (NDJSON JSON-RPC 2.0 over stdio)."""

from __future__ import annotations

import os
import threading
import time
from typing import Any

from workers.automation.dag import WorkflowEngine
from workers.automation.focus import FocusManager
from workers.automation.routines import RoutineManager, parse_routine_from_text
from workers.automation.triggers import TriggerEngine
from workers.automation.workspaces import WorkspaceManager
from workers.common.paths import resolve_paths
from workers.common.rpc import JsonRpcServer, log_stderr


class AutomationWorker:
    def __init__(self) -> None:
        self.paths = resolve_paths()
        self.rpc = JsonRpcServer(worker_name="automation")
        self._lock = threading.Lock()
        self.triggers = TriggerEngine(
            db_path=self.paths.jarvis_db,
            on_triggered=lambda evt: self.rpc.notify("automation.triggered", evt),
        )
        self.focus = FocusManager(
            db_path=self.paths.jarvis_db,
            on_tick=lambda snap: self.rpc.notify("focus.tick", snap),
        )
        self.workspaces = WorkspaceManager(db_path=self.paths.jarvis_db)
        self.dag = WorkflowEngine(
            db_path=self.paths.jarvis_db,
            on_notify=lambda payload: self.rpc.notify("automation.dag_notify", payload),
        )
        self.routines = RoutineManager(
            db_path=self.paths.jarvis_db,
            on_notify=lambda payload: self.rpc.notify("routine.ran", payload),
        )
        self._bg_thread: threading.Thread | None = None
        self._register_handlers()

    def _register_handlers(self) -> None:
        self.rpc.register("ping", self._handle_ping)

        # Rules / Triggers
        self.rpc.register("automation.rule_create", self._handle_rule_create)
        self.rpc.register("automation.rule_list", self._handle_rule_list)
        self.rpc.register("automation.rule_toggle", self._handle_rule_toggle)
        self.rpc.register("automation.rule_delete", self._handle_rule_delete)
        self.rpc.register("automation.evaluate_tick", self._handle_evaluate_tick)

        # Focus & Pomodoro
        self.rpc.register("focus.start", self._handle_focus_start)
        self.rpc.register("focus.pause", self._handle_focus_pause)
        self.rpc.register("focus.resume", self._handle_focus_resume)
        self.rpc.register("focus.stop", self._handle_focus_stop)
        self.rpc.register("focus.status", self._handle_focus_status)
        self.rpc.register("focus.tick", self._handle_focus_tick)
        self.rpc.register("focus.record_distraction", self._handle_focus_distraction)

        # Workspaces
        self.rpc.register("workspace.capture", self._handle_ws_capture)
        self.rpc.register("workspace.restore", self._handle_ws_restore)
        self.rpc.register("workspace.list", self._handle_ws_list)
        self.rpc.register("workspace.delete", self._handle_ws_delete)

        # DAG Workflows
        self.rpc.register("dag.save", self._handle_dag_save)
        self.rpc.register("dag.list", self._handle_dag_list)
        self.rpc.register("dag.run", self._handle_dag_run)
        self.rpc.register("dag.runs", self._handle_dag_runs)

        # v2 Simple Routines
        self.rpc.register("routines.presets", lambda _p: {"presets": self.routines.presets()})
        self.rpc.register("routines.list", lambda _p: {"routines": self.routines.list_routines()})
        self.rpc.register("routines.save", lambda p: self.routines.save_routine(p))
        self.rpc.register(
            "routines.toggle",
            lambda p: self.routines.toggle_routine(int(p.get("id", 0)), bool(p.get("enabled", True))),
        )
        self.rpc.register(
            "routines.delete",
            lambda p: {"deleted": self.routines.delete_routine(int(p.get("id", 0)))},
        )
        self.rpc.register(
            "routines.parse_text",
            lambda p: parse_routine_from_text(str(p.get("text", ""))),
        )
        self.rpc.register("routines.run", self._handle_routine_run)

        self.rpc.register("shutdown", self._handle_shutdown)

    def _handle_ping(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "ok",
            "worker": "automation",
            "focus_state": self.focus.state,
            "rules_count": len(self.triggers.list_rules()),
            "timestamp": time.time(),
        }

    def _handle_rule_create(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.triggers.create_rule(
            name=str(params.get("name", "")),
            trigger_type=str(params.get("trigger_type", "")),
            trigger_config=dict(params.get("trigger_config", {})),
            action=dict(params.get("action", {})),
            cooldown_s=int(params.get("cooldown_s", 60)),
            enabled=bool(params.get("enabled", True)),
        )

    def _handle_rule_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"rules": self.triggers.list_rules()}

    def _handle_rule_toggle(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.triggers.toggle_rule(
            rule_id=params.get("rule_id"),
            name=params.get("name"),
            enabled=params.get("enabled"),
        )

    def _handle_rule_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        deleted = self.triggers.delete_rule(
            rule_id=params.get("rule_id"),
            name=params.get("name"),
        )
        return {"deleted": deleted}

    def _handle_evaluate_tick(self, params: dict[str, Any]) -> dict[str, Any]:
        events = self.triggers.evaluate_tick(
            os_state=params.get("os_state"),
            now_iso=params.get("now_iso"),
        )
        return {"triggered": events, "count": len(events)}

    def _handle_focus_start(self, params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            return self.focus.start(
                focus_min=int(params.get("focus_min", 25)),
                break_min=int(params.get("break_min", 5)),
                long_break_min=int(params.get("long_break_min", 15)),
                mode=str(params.get("mode", "focus")),
                shield_enabled=bool(params.get("shield_enabled", True)),
                blocked_apps=params.get("blocked_apps"),
            )

    def _handle_focus_pause(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            return self.focus.pause()

    def _handle_focus_resume(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            return self.focus.resume()

    def _handle_focus_stop(self, params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            return self.focus.stop(completed=bool(params.get("completed", False)))

    def _handle_focus_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            return self.focus.status()

    def _handle_focus_tick(self, params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            return self.focus.tick(
                elapsed_s=int(params.get("elapsed_s", 1)),
                active_window_title=str(params.get("active_window_title", "")),
                active_process=str(params.get("active_process", "")),
                auto_advance=bool(params.get("auto_advance", True)),
            )

    def _handle_focus_distraction(self, params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            return self.focus.record_distraction(app_or_reason=str(params.get("source", "")))

    def _handle_ws_capture(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.workspaces.capture(
            name=str(params.get("name", "")),
            apps=params.get("apps"),
            urls=params.get("urls"),
        )

    def _handle_ws_restore(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.workspaces.restore(
            name=str(params.get("name", "")),
            dry_run=bool(params.get("dry_run", False)),
        )

    def _handle_ws_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"workspaces": self.workspaces.list_snapshots()}

    def _handle_ws_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"deleted": self.workspaces.delete_snapshot(str(params.get("name", "")))}

    def _handle_dag_save(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.dag.save(
            name=str(params.get("name", "")),
            nodes=list(params.get("nodes", [])),
            edges=list(params.get("edges", [])),
            trigger_phrase=str(params.get("trigger_phrase", "")),
            enabled=bool(params.get("enabled", True)),
        )

    def _handle_dag_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"workflows": self.dag.list_workflows()}

    def _handle_dag_run(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.dag.run(
            workflow_id=params.get("workflow_id"),
            name=params.get("name"),
            initial_vars=params.get("initial_vars"),
        )

    def _handle_dag_runs(self, params: dict[str, Any]) -> dict[str, Any]:
        return {
            "runs": self.dag.list_runs(
                workflow_id=params.get("workflow_id"),
                limit=int(params.get("limit", 50)),
            )
        }

    def _handle_routine_run(self, params: dict[str, Any]) -> dict[str, Any]:
        rid = int(params["id"]) if params.get("id") is not None else None
        nop = str(params["name_or_phrase"]) if params.get("name_or_phrase") else None

        def _exec_step(step: dict[str, Any]) -> dict[str, Any]:
            stype = str(step.get("type") or "")
            val = step.get("value")
            if stype == "start_focus":
                return self.focus.start(focus_min=max(1, int(val or 25)))
            if stype == "notify":
                self.rpc.notify("routine.notify", {"message": str(val or "")})
                return {"notified": str(val or "")}
            return {"queued": True, "type": stype, "value": val}

        return self.routines.run_routine(routine_id=rid, name_or_phrase=nop, step_executor=_exec_step)

    def _handle_shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self.rpc.request_stop()
        return {"bye": True}

    def _bg_loop(self) -> None:
        while not self.rpc.stop_event.wait(1.0):
            with self._lock:
                if self.focus.state != "idle" and not self.focus.paused:
                    self.focus.tick(elapsed_s=1)
            try:
                self.triggers.evaluate_tick()
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"Trigger tick error: {exc}", worker="automation")

    def run(self) -> None:
        if os.environ.get("JARVIS_AUTOMATION_BG") == "1":
            self._bg_thread = threading.Thread(target=self._bg_loop, name="jarvis-auto-bg", daemon=True)
            self._bg_thread.start()
        try:
            self.rpc.serve_forever()
        finally:
            self.rpc.request_stop()
            if self._bg_thread is not None and self._bg_thread.is_alive():
                self._bg_thread.join(timeout=0.5)
            log_stderr("Worker shut down cleanly", worker="automation")


def main() -> None:
    worker = AutomationWorker()
    worker.run()


if __name__ == "__main__":
    main()
