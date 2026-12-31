"""Executable vision sidecar worker (OCR + QR) over NDJSON JSON-RPC 2.0."""

from __future__ import annotations

import os
import time
from typing import Any

from workers.common.db_schema import init_jarvis_db
from workers.common.paths import resolve_paths
from workers.common.rpc import JsonRpcServer, RpcError, log_stderr
from workers.vision.ocr import OcrBackendFn, OcrEngine
from workers.vision.qr import QrEngine


class VisionWorker:
    def __init__(
        self,
        headless: bool | None = None,
        ocr_backend: OcrBackendFn | None = None,
    ) -> None:
        self.paths = resolve_paths()
        init_jarvis_db(self.paths.jarvis_db)
        if headless is None:
            headless = os.environ.get("JARVIS_VISION_HEADLESS", "") == "1"
        self.headless = headless

        self.rpc = JsonRpcServer(worker_name="vision")
        self.ocr = OcrEngine(backend_fn=ocr_backend, headless=self.headless)
        self.qr = QrEngine(
            db_path=self.paths.jarvis_db,
            vault_dir=self.paths.vault_dir,
            headless=self.headless,
        )
        self._register_handlers()

    def _register_handlers(self) -> None:
        self.rpc.register("ping", self._handle_ping)
        self.rpc.register("ocr.read_screen", self._handle_ocr_read_screen)
        self.rpc.register("qr.scan", self._handle_qr_scan)
        self.rpc.register("qr.generate", self._handle_qr_generate)

    def _handle_ping(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "ok",
            "worker": "vision",
            "headless": self.headless,
            "timestamp": time.time(),
        }

    def _handle_ocr_read_screen(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return self.ocr.read_screen(
                mode=str(params.get("mode", "full")),
                region=params.get("region"),
                path=params.get("path"),
                language=str(params.get("language", "auto")),
            )
        except FileNotFoundError as exc:
            raise RpcError(-32004, str(exc)) from exc
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc

    def _handle_qr_scan(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return self.qr.scan(
                mode=str(params.get("mode", "file")),
                path=params.get("path"),
                region=params.get("region"),
            )
        except FileNotFoundError as exc:
            raise RpcError(-32004, str(exc)) from exc
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc

    def _handle_qr_generate(self, params: dict[str, Any]) -> dict[str, Any]:
        text = params.get("text")
        if not text:
            raise RpcError(-32602, "qr.generate requires 'text'")
        try:
            return self.qr.generate(
                text=str(text),
                filename=params.get("filename"),
            )
        except ValueError as exc:
            raise RpcError(-32602, str(exc)) from exc

    def run(self) -> None:
        try:
            self.rpc.serve_forever()
        finally:
            log_stderr("Worker shut down cleanly", worker="vision")


def main() -> None:
    worker = VisionWorker()
    worker.run()


if __name__ == "__main__":
    main()
