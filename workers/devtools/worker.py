"""Phase 7 DevTools sidecar worker (NDJSON JSON-RPC 2.0 over stdio)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from workers.common.paths import resolve_paths
from workers.common.rpc import JsonRpcServer, log_stderr
from workers.devtools.git_tools import git_branch, git_diff, git_log, git_status
from workers.devtools.sys_tools import (
    list_listening_ports,
    list_top_processes,
    read_tail,
    run_script,
)


class DevToolsWorker:
    def __init__(self) -> None:
        self.paths = resolve_paths()
        self.rpc = JsonRpcServer(worker_name="devtools")
        self.repo_root = Path(__file__).resolve().parents[2]
        self._register_handlers()

    def _register_handlers(self) -> None:
        self.rpc.register("ping", self._handle_ping)
        self.rpc.register("dev.git_status", self._handle_git_status)
        self.rpc.register("dev.git_log", self._handle_git_log)
        self.rpc.register("dev.git_diff", self._handle_git_diff)
        self.rpc.register("dev.git_branch", self._handle_git_branch)
        self.rpc.register("dev.ports", self._handle_ports)
        self.rpc.register("dev.processes", self._handle_processes)
        self.rpc.register("dev.tail_log", self._handle_tail_log)
        self.rpc.register("dev.run_script", self._handle_run_script)
        self.rpc.register("shutdown", self._handle_shutdown)

    def _resolve_repo(self, params: dict[str, Any]) -> Path:
        raw = str(params.get("repo_path") or "").strip()
        return Path(raw) if raw else self.repo_root

    def _handle_ping(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "ok",
            "worker": "devtools",
            "repo_root": str(self.repo_root),
            "timestamp": time.time(),
        }

    def _handle_git_status(self, params: dict[str, Any]) -> dict[str, Any]:
        return git_status(self._resolve_repo(params))

    def _handle_git_log(self, params: dict[str, Any]) -> dict[str, Any]:
        return git_log(self._resolve_repo(params), limit=int(params.get("limit", 15)))

    def _handle_git_diff(self, params: dict[str, Any]) -> dict[str, Any]:
        return git_diff(self._resolve_repo(params), cached=bool(params.get("cached", False)))

    def _handle_git_branch(self, params: dict[str, Any]) -> dict[str, Any]:
        return git_branch(self._resolve_repo(params))

    def _handle_ports(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"ports": list_listening_ports(limit=int(params.get("limit", 100)))}

    def _handle_processes(self, params: dict[str, Any]) -> dict[str, Any]:
        return {
            "processes": list_top_processes(
                limit=int(params.get("limit", 20)),
                sort_by=str(params.get("sort_by", "memory")),
            )
        }

    def _allowed_log_roots(self) -> list[Path]:
        return [
            self.paths.root.resolve(strict=False),
            self.paths.vault_dir.resolve(strict=False),
            (self.repo_root / "scripts").resolve(strict=False),
            (self.repo_root / "workers").resolve(strict=False),
            (self.repo_root / "logs").resolve(strict=False),
        ]

    def _allowed_script_roots(self) -> list[Path]:
        return [
            (self.repo_root / "scripts").resolve(strict=False),
            self.paths.skills_dir.resolve(strict=False),
            self.paths.vault_dir.resolve(strict=False),
        ]

    @staticmethod
    def _is_within(target: Path, roots: list[Path]) -> bool:
        resolved = target.resolve(strict=False)
        for root in roots:
            try:
                resolved.relative_to(root)
                return True
            except ValueError:
                continue
        return False

    def _handle_tail_log(self, params: dict[str, Any]) -> dict[str, Any]:
        raw_path = str(params.get("path", "")).strip()
        if not raw_path:
            raise ValueError("Missing 'path' parameter")
        target = Path(raw_path).resolve(strict=False)
        if not self._is_within(target, self._allowed_log_roots()):
            raise PermissionError(f"Log path '{target}' is outside allowed directories")
        return read_tail(target, lines=int(params.get("lines", 100)))

    def _handle_run_script(self, params: dict[str, Any]) -> dict[str, Any]:
        raw_path = str(params.get("script_path") or params.get("path") or "").strip()
        if not raw_path:
            raise ValueError("Missing 'script_path' parameter")
        return run_script(
            script_path=Path(raw_path),
            args=params.get("args"),
            allowed_roots=self._allowed_script_roots(),
            confirmed=bool(params.get("confirmed", False)),
            timeout_s=float(params.get("timeout_s", 15.0)),
        )

    def _handle_shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self.rpc.request_stop()
        return {"bye": True}

    def run(self) -> None:
        try:
            self.rpc.serve_forever()
        finally:
            log_stderr("Worker shut down cleanly", worker="devtools")


def main() -> None:
    worker = DevToolsWorker()
    worker.run()


if __name__ == "__main__":
    main()
