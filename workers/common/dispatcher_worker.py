"""Executable NDJSON JSON-RPC 2.0 dispatcher worker wrapping CommandDispatcher."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from workers.common.dispatcher import CommandDispatcher, WorkerCaller
from workers.common.paths import resolve_paths
from workers.common.rpc import JsonRpcServer, RpcError, log_stderr

WORKER_MODULES: dict[str, str] = {
    "audio_wake": "workers.audio_wake.worker",
    "stt_parser": "workers.stt_parser.worker",
    "productivity": "workers.productivity.worker",
    "vision": "workers.vision.worker",
    "web_oauth": "workers.web_oauth.worker",
    "knowledge": "workers.knowledge.worker",
    "automation": "workers.automation.worker",
    "devtools": "workers.devtools.worker",
}


class SubprocessRpcClient:
    """Thread-safe NDJSON JSON-RPC 2.0 client to a child Python worker."""

    def __init__(self, name: str, module: str, repo_root: Path, data_dir: Path) -> None:
        self.name = name
        self.module = module
        self.repo_root = repo_root
        self.data_dir = data_dir
        self.proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._pending: dict[int, tuple[threading.Event, dict[str, Any] | None]] = {}
        self._next_id = 1

    def ensure_started(self) -> None:
        with self._lock:
            if self.proc is not None and self.proc.poll() is None:
                return
            env = os.environ.copy()
            env["PYTHONPATH"] = str(self.repo_root)
            env["JARVIS_DATA_DIR"] = str(self.data_dir)
            if os.environ.get("JARVIS_DISPATCHER_HEADLESS") == "1":
                env.setdefault("JARVIS_AUDIO_HEADLESS", "1")
                env.setdefault("JARVIS_PRODUCTIVITY_HEADLESS", "1")
                env.setdefault("JARVIS_VISION_HEADLESS", "1")
                env.setdefault("JARVIS_CLIPBOARD_DISABLED", "1")
                env.setdefault("JARVIS_WEB_MONITOR_POLL", "0")
            creationflags = 0x08000000 if sys.platform == "win32" else 0
            self.proc = subprocess.Popen(
                [sys.executable, "-u", "-m", self.module],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                cwd=str(self.repo_root),
                env=env,
                creationflags=creationflags,
            )
            threading.Thread(target=self._read_stdout, daemon=True).start()
            threading.Thread(target=self._read_stderr, daemon=True).start()

    def _read_stdout(self) -> None:
        proc = self.proc
        if proc is None or proc.stdout is None:
            return
        for line in proc.stdout:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                data = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if "id" in data and ("result" in data or "error" in data):
                req_id = data.get("id")
                with self._lock:
                    slot = self._pending.pop(req_id, None)
                    if slot is not None:
                        evt, _ = slot
                        self._pending[req_id] = (evt, data)
                        evt.set()

    def _read_stderr(self) -> None:
        proc = self.proc
        if proc is None or proc.stderr is None:
            return
        for line in proc.stderr:
            stripped = line.strip()
            if stripped:
                log_stderr(f"[{self.name}] {stripped}", worker="dispatcher")

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 15.0) -> Any:
        self.ensure_started()
        assert self.proc is not None and self.proc.stdin is not None
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
            evt = threading.Event()
            self._pending[req_id] = (evt, None)
            line = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()

        if not evt.wait(timeout=timeout):
            with self._lock:
                self._pending.pop(req_id, None)
            raise TimeoutError(f"RPC timeout waiting for {self.name}.{method}")

        with self._lock:
            _, data = self._pending.pop(req_id, (evt, None))
        if not data:
            return None
        if "error" in data:
            raise RuntimeError(str(data["error"].get("message", "RPC error")))
        return data.get("result")

    def stop(self) -> None:
        proc = self.proc
        if proc is None:
            return
        if proc.poll() is None:
            try:
                self.call("shutdown", {}, timeout=1.0)
            except Exception:  # noqa: BLE001
                pass
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=2.0)
                except Exception:  # noqa: BLE001
                    pass
        self.proc = None


class SubprocessWorkerPool:
    """Lazy subprocess pool for all 8 workers inside dispatcher_worker."""

    def __init__(self, repo_root: Path, data_dir: Path) -> None:
        self.repo_root = repo_root
        self.data_dir = data_dir
        self._lock = threading.Lock()
        self._clients: dict[str, SubprocessRpcClient] = {}

    def call_worker(self, worker: str, method: str, params: dict[str, Any]) -> Any:
        if worker not in WORKER_MODULES:
            raise ValueError(f"Unknown worker '{worker}'")
        with self._lock:
            client = self._clients.get(worker)
            if client is None:
                client = SubprocessRpcClient(
                    name=worker,
                    module=WORKER_MODULES[worker],
                    repo_root=self.repo_root,
                    data_dir=self.data_dir,
                )
                self._clients[worker] = client
        return client.call(method, params)

    def stop_all(self) -> None:
        with self._lock:
            clients = list(self._clients.values())
            self._clients.clear()
        for c in clients:
            c.stop()


class SupervisorHttpClient:
    """Routes dispatcher worker RPCs through the single Rust WorkerSupervisor (zero duplicate workers)."""

    def __init__(self, port: int, token: str) -> None:
        self.url = f"http://127.0.0.1:{int(port)}/rpc"
        self.token = token

    def call_worker(self, worker: str, method: str, params: dict[str, Any], timeout: float = 20.0) -> Any:
        body = json.dumps(
            {
                "worker": worker,
                "method": method,
                "params": params or {},
                "timeout_ms": int(timeout * 1000),
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            self.url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.token}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout + 2.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Supervisor bridge HTTP {exc.code}: {exc.reason}") from exc
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Supervisor bridge call failed for {worker}.{method}: {exc}") from exc
        if not data.get("ok"):
            raise RuntimeError(str(data.get("error") or f"RPC failed: {worker}.{method}"))
        return data.get("result")


class DispatcherWorker:
    def __init__(self, call_worker: WorkerCaller | None = None) -> None:
        self.paths = resolve_paths()
        self.repo_root = Path(__file__).resolve().parents[2]
        self.rpc = JsonRpcServer(worker_name="dispatcher")
        self._pool: SubprocessWorkerPool | None = None
        self._bridge_client: SupervisorHttpClient | None = None
        if call_worker is None:
            sup_port = os.environ.get("JARVIS_SUPERVISOR_PORT", "").strip()
            sup_tok = os.environ.get("JARVIS_SUPERVISOR_TOKEN", "").strip()
            if sup_port.isdigit() and sup_tok:
                self._bridge_client = SupervisorHttpClient(int(sup_port), sup_tok)
                caller = self._bridge_client.call_worker
                log_stderr(f"Using singleton Rust supervisor bridge on port {sup_port}", worker="dispatcher")
            else:
                self._pool = SubprocessWorkerPool(self.repo_root, self.paths.root)
                caller = self._pool.call_worker
        else:
            caller = call_worker

        self.dispatcher = CommandDispatcher(
            db_path=self.paths.jarvis_db,
            settings_db_path=self.paths.settings_db,
            skills_dir=self.repo_root / "skills",
            vault_dir=self.paths.vault_dir,
            call_worker=caller,
            skip_screenshot_delay=os.environ.get("JARVIS_DISPATCHER_HEADLESS") == "1",
        )
        self._register_handlers()

    def _register_handlers(self) -> None:
        self.rpc.register("ping", self._handle_ping)
        self.rpc.register("dispatcher.execute", self._handle_execute)
        self.rpc.register("dispatcher.undo", self._handle_undo)
        self.rpc.register("dispatcher.disambiguate", self._handle_disambiguate)
        self.rpc.register("dispatcher.fill_slot", self._handle_fill_slot)
        self.rpc.register("skills.list", self._handle_skills_list)
        self.rpc.register("skills.toggle", self._handle_skills_toggle)
        self.rpc.register("skills.run", self._handle_skills_run)
        self.rpc.register("shutdown", self._handle_shutdown)

    def _handle_ping(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "ok",
            "worker": "dispatcher",
            "timestamp": time.time(),
        }

    def _handle_execute(self, params: dict[str, Any]) -> dict[str, Any]:
        command = params.get("command")
        if command is None:
            raise RpcError(-32602, "dispatcher.execute requires 'command'")
        prev_hwnd = int(params.get("prev_hwnd", 0) or 0)
        confirmed = bool(params.get("confirmed", False))
        region = params.get("region")
        cards_context = params.get("cards_context")
        skip_tts = bool(params.get("skip_tts", False))
        if "skip_screenshot_delay" in params:
            self.dispatcher.skip_screenshot_delay = bool(params["skip_screenshot_delay"])
        return self.dispatcher.execute(
            str(command),
            prev_hwnd=prev_hwnd,
            confirmed=confirmed,
            region=region,
            cards_context=cards_context,
            skip_tts=skip_tts,
        )

    def _handle_undo(self, params: dict[str, Any]) -> dict[str, Any]:
        aid = params.get("action_id")
        return self.dispatcher.undo(action_id=int(aid) if aid is not None else None)

    def _handle_disambiguate(self, params: dict[str, Any]) -> dict[str, Any]:
        choice = params.get("choice")
        if choice is None:
            raise RpcError(-32602, "dispatcher.disambiguate requires 'choice'")
        return self.dispatcher.resolve_disambiguation(
            choice,
            prev_hwnd=int(params.get("prev_hwnd", 0) or 0),
            confirmed=bool(params.get("confirmed", False)),
            skip_tts=bool(params.get("skip_tts", False)),
        )

    def _handle_skills_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"skills": self.dispatcher.plugin_manager.list_skills()}

    def _handle_skills_toggle(self, params: dict[str, Any]) -> dict[str, Any]:
        skill_id = str(params.get("skill_id", "")).strip()
        if not skill_id:
            raise RpcError(-32602, "skills.toggle requires 'skill_id'")
        enabled = bool(params.get("enabled", True))
        try:
            return self.dispatcher.plugin_manager.set_enabled(skill_id, enabled)
        except ValueError as exc:
            raise RpcError(-32004, str(exc)) from exc

    def _handle_skills_run(self, params: dict[str, Any]) -> dict[str, Any]:
        skill_id = str(params.get("skill_id", "")).strip()
        intent = str(params.get("intent", "")).strip()
        if not skill_id or not intent:
            raise RpcError(-32602, "skills.run requires 'skill_id' and 'intent'")
        skill_params = dict(params.get("params") or {})
        try:
            return self.dispatcher.plugin_manager.execute(skill_id, intent, skill_params)
        except Exception as exc:  # noqa: BLE001
            raise RpcError(-32000, str(exc)) from exc

    def _handle_fill_slot(self, params: dict[str, Any]) -> dict[str, Any]:
        intent = str(params.get("intent", "")).strip()
        slot_name = str(params.get("slot_name", "")).strip()
        value = str(params.get("value", "")).strip()
        if not intent or not slot_name:
            raise RpcError(-32602, "dispatcher.fill_slot requires 'intent' and 'slot_name'")
        return self.dispatcher.fill_slot(
            intent=intent,
            slot_name=slot_name,
            value=value,
            slots=params.get("slots"),
            prev_hwnd=int(params.get("prev_hwnd", 0) or 0),
            confirmed=bool(params.get("confirmed", False)),
            skip_tts=bool(params.get("skip_tts", False)),
        )

    def _handle_shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self.rpc.request_stop()
        return {"bye": True}

    def run(self) -> None:
        try:
            self.rpc.serve_forever()
        finally:
            if self._pool is not None:
                self._pool.stop_all()
            log_stderr("Worker shut down cleanly", worker="dispatcher")


def main() -> None:
    worker = DispatcherWorker()
    worker.run()


if __name__ == "__main__":
    main()
