"""Phase 5 Knowledge Engine sidecar worker (NDJSON JSON-RPC 2.0 over stdio)."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from workers.common.paths import resolve_paths
from workers.common.rpc import JsonRpcServer, log_stderr
from workers.knowledge.extractive_qa import ExtractiveQA
from workers.knowledge.graph import KnowledgeGraph
from workers.knowledge.retriever import HybridRetriever
from workers.knowledge.watcher import SmartVaultWatcher


class KnowledgeWorker:
    def __init__(self) -> None:
        self.paths = resolve_paths()
        self.rpc = JsonRpcServer(worker_name="knowledge")
        self.retriever = HybridRetriever(db_path=self.paths.jarvis_db)
        self.qa = ExtractiveQA(self.retriever)
        self.graph = KnowledgeGraph(db_path=self.paths.jarvis_db)
        self.watcher = SmartVaultWatcher(
            vault_dir=self.paths.vault_dir,
            retriever=self.retriever,
            graph=self.graph,
            on_indexed=lambda payload: self.rpc.notify("knowledge.indexed", payload),
            stop_event=self.rpc.stop_event,
        )
        self._register_handlers()

    def _register_handlers(self) -> None:
        self.rpc.register("ping", self._handle_ping)
        self.rpc.register("knowledge.index_vault", self._handle_index_vault)
        self.rpc.register("knowledge.index_file", self._handle_index_file)
        self.rpc.register("knowledge.search", self._handle_search)
        self.rpc.register("knowledge.ask", self._handle_ask)
        self.rpc.register("knowledge.graph", self._handle_graph)
        self.rpc.register("knowledge.backlinks", self._handle_backlinks)
        self.rpc.register("knowledge.find_duplicates", self._handle_find_duplicates)
        self.rpc.register("knowledge.get_stats", self._handle_get_stats)
        self.rpc.register("shutdown", self._handle_shutdown)

    def _handle_ping(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "status": "ok",
            "worker": "knowledge",
            "stats": self.retriever.get_stats(),
            "timestamp": time.time(),
        }

    def _handle_index_vault(self, params: dict[str, Any]) -> dict[str, Any]:
        target = Path(params["path"]) if params.get("path") else self.paths.vault_dir
        res = self.watcher.scan_once(target_dir=target)
        return {**res, "stats": self.retriever.get_stats()}

    def _handle_index_file(self, params: dict[str, Any]) -> dict[str, Any]:
        raw_path = str(params.get("path", "")).strip()
        if not raw_path:
            raise ValueError("Missing 'path' parameter")
        return self.watcher.index_file(Path(raw_path), rebuild_lsa=bool(params.get("rebuild_lsa", True)))

    def _handle_search(self, params: dict[str, Any]) -> dict[str, Any]:
        query = str(params.get("query", "")).strip()
        top_k = int(params.get("top_k", 5))
        results = self.retriever.search(query, top_k=top_k)
        return {"query": query, "results": results}

    def _handle_ask(self, params: dict[str, Any]) -> dict[str, Any]:
        question = str(params.get("question", "")).strip()
        top_k = int(params.get("top_k", 6))
        return self.qa.answer(question, top_k_chunks=top_k)

    def _handle_graph(self, params: dict[str, Any]) -> dict[str, Any]:
        include_entities = bool(params.get("include_entities", True))
        return self.graph.get_graph(include_entities=include_entities)

    def _handle_backlinks(self, params: dict[str, Any]) -> dict[str, Any]:
        target = str(params.get("path") or params.get("target") or "").strip()
        return {"target": target, "backlinks": self.graph.backlinks(target)}

    def _handle_find_duplicates(self, params: dict[str, Any]) -> dict[str, Any]:
        threshold = float(params.get("threshold", 0.85))
        return self.watcher.find_duplicates(similarity_threshold=threshold)

    def _handle_get_stats(self, _params: dict[str, Any]) -> dict[str, Any]:
        return self.retriever.get_stats()

    def _handle_shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self.watcher.stop()
        self.rpc.request_stop()
        return {"bye": True}

    def run(self) -> None:
        if os.environ.get("JARVIS_KNOWLEDGE_WATCH") == "1":
            self.watcher.start()
        try:
            self.rpc.serve_forever()
        finally:
            self.watcher.stop()
            log_stderr("Worker shut down cleanly", worker="knowledge")


def main() -> None:
    worker = KnowledgeWorker()
    worker.run()


if __name__ == "__main__":
    main()
