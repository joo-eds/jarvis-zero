"""Strict NDJSON JSON-RPC 2.0 framing over stdio (stderr-only logging)."""

from __future__ import annotations

import json
import sys
import threading
from dataclasses import dataclass
from typing import Any, Callable


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


@dataclass(frozen=True)
class RpcRequest:
    id: int | str | None
    method: str
    params: dict[str, Any]


def log_stderr(message: str, worker: str = "audio_wake") -> None:
    """Emit diagnostic logs exclusively to stderr so stdout stays pure NDJSON."""
    sys.stderr.write(f"[{worker}] {message}\n")
    sys.stderr.flush()


def parse_request_line(line: str) -> RpcRequest:
    try:
        payload = json.loads(line)
    except json.JSONDecodeError as exc:
        raise RpcError(-32700, f"Parse error: {exc}") from exc

    if not isinstance(payload, dict):
        raise RpcError(-32600, "Invalid Request: expected JSON object")

    method = payload.get("method")
    if not isinstance(method, str) or not method:
        raise RpcError(-32600, "Invalid Request: missing method string")

    params = payload.get("params", {})
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise RpcError(-32602, "Invalid Params: expected JSON object")

    msg_id = payload.get("id")
    if msg_id is not None and not isinstance(msg_id, (int, str)):
        raise RpcError(-32600, "Invalid Request: id must be int, string, or null")

    return RpcRequest(id=msg_id, method=method, params=params)


def make_response(msg_id: int | str | None, result: Any) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}, separators=(",", ":"))


def make_error(msg_id: int | str | None, code: int, message: str, data: Any = None) -> str:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": err}, separators=(",", ":"))


def make_notification(method: str, params: dict[str, Any]) -> str:
    return json.dumps({"jsonrpc": "2.0", "method": method, "params": params}, separators=(",", ":"))


HandlerFn = Callable[[dict[str, Any]], Any]


class JsonRpcServer:
    """Thread-safe NDJSON JSON-RPC 2.0 server over stdin/stdout."""

    def __init__(
        self,
        worker_name: str = "worker",
        stop_event: threading.Event | None = None,
    ) -> None:
        self.worker_name = worker_name
        self._handlers: dict[str, HandlerFn] = {}
        self._write_lock = threading.Lock()
        self._stop_event = stop_event if stop_event is not None else threading.Event()
        self.register("shutdown", self._default_shutdown)

    @property
    def stop_event(self) -> threading.Event:
        return self._stop_event

    def _default_shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self.request_stop()
        return {"bye": True}

    def register(self, method: str, handler: HandlerFn) -> None:
        self._handlers[method] = handler

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._write_line(make_notification(method, params))

    def request_stop(self) -> None:
        self._stop_event.set()

    def should_stop(self) -> bool:
        return self._stop_event.is_set()

    def _write_line(self, line: str) -> None:
        with self._write_lock:
            try:
                sys.stdout.write(line + "\n")
                sys.stdout.flush()
            except BrokenPipeError:
                self._stop_event.set()

    def serve_forever(self) -> None:
        """Read NDJSON requests line-by-line from stdin until EOF or stop requested."""
        while not self._stop_event.is_set():
            line = sys.stdin.readline()
            if not line:
                self._stop_event.set()
                break
            stripped = line.strip()
            if not stripped:
                continue

            req_id: int | str | None = None
            try:
                req = parse_request_line(stripped)
                req_id = req.id
                handler = self._handlers.get(req.method)
                if handler is None:
                    if req_id is not None:
                        self._write_line(make_error(req_id, -32601, f"Method not found: {req.method}"))
                    continue
                result = handler(req.params)
                if req.method == "shutdown":
                    self._stop_event.set()
                if req_id is not None:
                    self._write_line(make_response(req_id, result))
            except RpcError as exc:
                self._write_line(make_error(req_id, exc.code, exc.message, exc.data))
            except Exception as exc:  # noqa: BLE001
                log_stderr(f"RPC handler exception: {exc}", worker=self.worker_name)
                if req_id is not None:
                    self._write_line(make_error(req_id, -32000, str(exc)))
