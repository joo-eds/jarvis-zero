"""Smart Vault watcher (watchdog live observer + deterministic scan_once) & duplicate detector."""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path
from typing import Any, Callable

from workers.common.db_schema import connect_jarvis_db
from workers.knowledge.chunker import SUPPORTED_EXTENSIONS, chunk_file, compute_sha256, extract_plain_text
from workers.knowledge.graph import KnowledgeGraph
from workers.knowledge.retriever import HybridRetriever


def _trigrams(text: str) -> set[str]:
    norm = " ".join(text.lower().split())
    if len(norm) < 3:
        return {norm} if norm else set()
    return {norm[i : i + 3] for i in range(len(norm) - 2)}


def _minhash_signature(trigrams: set[str], num_hashes: int = 64) -> list[int]:
    if not trigrams:
        return [0] * num_hashes
    sig = [0xFFFFFFFF] * num_hashes
    for tg in trigrams:
        digest = hashlib.blake2b(tg.encode("utf-8"), digest_size=8).digest()
        base = int.from_bytes(digest, "little")
        for i in range(num_hashes):
            h = ((base * (i * 2654435761 + 1)) ^ (i * 0x9E3779B9)) & 0xFFFFFFFF
            if h < sig[i]:
                sig[i] = h
    return sig


def _trigram_jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


class SmartVaultWatcher:
    """Indexes Vault files, watches live updates via watchdog, and finds exact/near duplicates."""

    def __init__(
        self,
        vault_dir: Path,
        retriever: HybridRetriever,
        graph: KnowledgeGraph,
        on_indexed: Callable[[dict[str, Any]], None] | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        self.vault_dir = vault_dir
        self.retriever = retriever
        self.graph = graph
        self.on_indexed = on_indexed
        self.stop_event = stop_event or threading.Event()
        self._observer: Any = None
        self._lock = threading.Lock()

    def _is_indexable(self, path: Path) -> bool:
        if not path.is_file():
            return False
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            return False
        # Exclude Vault/trash
        try:
            rel = path.resolve().relative_to(self.vault_dir.resolve())
            if rel.parts and rel.parts[0].lower() == "trash":
                return False
        except ValueError:
            pass
        return True

    def index_file(self, path: Path, rebuild_lsa: bool = True) -> dict[str, Any]:
        resolved = path.resolve()
        if not self._is_indexable(resolved):
            return {"indexed": False, "file_path": str(resolved), "chunks_count": 0}
        with self._lock:
            chunks = chunk_file(resolved)
            count = self.retriever.upsert_file_chunks(str(resolved), chunks, rebuild_lsa=rebuild_lsa)
            plain_text = "\n".join(c.content for c in chunks)
            self.graph.update_file_links(str(resolved), plain_text)
        payload = {"file_path": str(resolved), "chunks_count": count}
        if self.on_indexed is not None:
            self.on_indexed(payload)
        return {"indexed": True, **payload}

    def scan_once(self, target_dir: Path | None = None) -> dict[str, Any]:
        root = (target_dir or self.vault_dir).resolve()
        root.mkdir(parents=True, exist_ok=True)

        conn = connect_jarvis_db(self.retriever.db_path)
        try:
            existing_rows = conn.execute(
                "SELECT DISTINCT file_path, mtime_ns, sha256 FROM knowledge_chunks"
            ).fetchall()
            existing_meta = {
                str(r["file_path"]): (int(r["mtime_ns"]), str(r["sha256"]))
                for r in existing_rows
            }
        finally:
            conn.close()

        disk_files: dict[str, Path] = {}
        for p in sorted(root.rglob("*")):
            if self._is_indexable(p):
                disk_files[str(p.resolve())] = p.resolve()

        indexed_files: list[str] = []
        skipped_files = 0
        total_chunks = 0
        errors: list[dict[str, str]] = []
        changed = False

        for fp, path_obj in disk_files.items():
            try:
                stat = path_obj.stat()
                mtime_ns = int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1e9)))
                prev = existing_meta.get(fp)
                if prev is not None and prev[0] == mtime_ns:
                    skipped_files += 1
                    continue
                sha = compute_sha256(path_obj)
                if prev is not None and prev[1] == sha:
                    skipped_files += 1
                    continue
                res = self.index_file(path_obj, rebuild_lsa=False)
                if res["indexed"]:
                    indexed_files.append(fp)
                    total_chunks += int(res["chunks_count"])
                    changed = True
            except Exception as exc:  # noqa: BLE001
                errors.append({"path": fp, "error": str(exc)})

        removed_files: list[str] = []
        for old_fp in list(existing_meta.keys()):
            if old_fp not in disk_files:
                try:
                    # Only prune missing files that belong under scanned root
                    Path(old_fp).relative_to(root)
                except ValueError:
                    continue
                self.retriever.remove_file(old_fp, rebuild_lsa=False)
                self.graph.remove_file_links(old_fp)
                removed_files.append(old_fp)
                changed = True

        if changed:
            self.retriever.rebuild_vectors()

        return {
            "indexed_files": indexed_files,
            "removed_files": removed_files,
            "skipped_files": skipped_files,
            "total_chunks_added": total_chunks,
            "errors": errors,
        }

    def find_duplicates(self, similarity_threshold: float = 0.85) -> dict[str, Any]:
        """Detect exact SHA-256 duplicates and near-duplicate files (trigram Jaccard >= 0.85)."""
        conn = connect_jarvis_db(self.retriever.db_path)
        try:
            rows = conn.execute(
                "SELECT file_path, sha256, content FROM knowledge_chunks ORDER BY file_path ASC, chunk_index ASC"
            ).fetchall()
        finally:
            conn.close()

        file_sha: dict[str, str] = {}
        file_texts: dict[str, list[str]] = {}
        for r in rows:
            fp = str(r["file_path"])
            file_sha[fp] = str(r["sha256"])
            file_texts.setdefault(fp, []).append(str(r["content"]))

        # 1. Exact duplicates by SHA-256
        by_hash: dict[str, list[str]] = {}
        for fp, sha in file_sha.items():
            if sha:
                by_hash.setdefault(sha, []).append(fp)
        exact_groups = [
            {"sha256": sha, "files": sorted(fps)}
            for sha, fps in by_hash.items()
            if len(fps) >= 2
        ]
        exact_pairs: set[tuple[str, str]] = set()
        for grp in exact_groups:
            fps = grp["files"]
            for i in range(len(fps)):
                for j in range(i + 1, len(fps)):
                    exact_pairs.add((fps[i], fps[j]))

        # 2. Near-duplicates via MinHash pre-filter + exact trigram Jaccard >= threshold
        files_list = sorted(file_texts.keys())
        trigram_map: dict[str, set[str]] = {}
        sig_map: dict[str, list[int]] = {}
        for fp in files_list:
            txt = "\n".join(file_texts[fp])
            if not txt.strip() and Path(fp).is_file():
                txt = extract_plain_text(Path(fp))
            tgs = _trigrams(txt)
            trigram_map[fp] = tgs
            sig_map[fp] = _minhash_signature(tgs)

        near_duplicates: list[dict[str, Any]] = []
        for i in range(len(files_list)):
            fa = files_list[i]
            tga = trigram_map[fa]
            if len(tga) < 10:
                continue
            siga = sig_map[fa]
            for j in range(i + 1, len(files_list)):
                fb = files_list[j]
                if (fa, fb) in exact_pairs:
                    continue
                tgb = trigram_map[fb]
                if len(tgb) < 10:
                    continue
                # Quick MinHash estimate before full Jaccard
                sigb = sig_map[fb]
                est = sum(1 for a, b in zip(siga, sigb) if a == b) / len(siga)
                if est < max(0.50, similarity_threshold - 0.25):
                    continue
                jac = _trigram_jaccard(tga, tgb)
                if jac >= similarity_threshold:
                    near_duplicates.append(
                        {
                            "file_a": fa,
                            "file_b": fb,
                            "similarity": round(jac, 4),
                        }
                    )

        return {
            "exact_duplicates": exact_groups,
            "near_duplicates": near_duplicates,
        }

    def start(self) -> None:
        try:
            from watchdog.events import FileSystemEventHandler  # type: ignore[import-not-found]
            from watchdog.observers import Observer  # type: ignore[import-not-found]
        except Exception:
            return

        watcher_ref = self

        class _Handler(FileSystemEventHandler):
            def on_modified(self, event):  # type: ignore[no-untyped-def]
                if not event.is_directory and not watcher_ref.stop_event.is_set():
                    p = Path(str(event.src_path))
                    if watcher_ref._is_indexable(p):
                        watcher_ref.index_file(p)

            def on_created(self, event):  # type: ignore[no-untyped-def]
                if not event.is_directory and not watcher_ref.stop_event.is_set():
                    p = Path(str(event.src_path))
                    if watcher_ref._is_indexable(p):
                        watcher_ref.index_file(p)

            def on_deleted(self, event):  # type: ignore[no-untyped-def]
                if not event.is_directory and not watcher_ref.stop_event.is_set():
                    fp = str(Path(str(event.src_path)).resolve())
                    watcher_ref.retriever.remove_file(fp)
                    watcher_ref.graph.remove_file_links(fp)

        self.vault_dir.mkdir(parents=True, exist_ok=True)
        obs = Observer()
        obs.daemon = True
        obs.schedule(_Handler(), str(self.vault_dir), recursive=True)
        obs.start()
        self._observer = obs

    def stop(self) -> None:
        self.stop_event.set()
        if self._observer is not None:
            try:
                self._observer.stop()
                self._observer.join(timeout=0.5)
            except Exception:
                pass
            self._observer = None
