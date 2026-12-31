"""Hybrid BM25 (FTS5 + lexical) + NumPy SVD/LSA vector retriever with RRF (k=60)."""

from __future__ import annotations

import math
import re
import sqlite3
from pathlib import Path
from typing import Any

import numpy as np

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso
from workers.knowledge.chunker import TextChunk

TOKEN_RE = re.compile(r"[a-zA-Z0-9_]{2,}")


def _tokenize(text: str) -> list[str]:
    return [t.lower() for t in TOKEN_RE.findall(text)]


def _sanitize_fts_query(query: str) -> str:
    tokens = _tokenize(query)
    if not tokens:
        return ""
    # OR-join tokens so multi-word natural queries retrieve partial & full lexical matches safely.
    return " OR ".join(f'"{t}"' for t in tokens[:16])


class HybridRetriever:
    """Manages knowledge_chunks, knowledge_fts, and knowledge_vectors (NumPy SVD LSA)."""

    def __init__(self, db_path: Path, max_lsa_dim: int = 64) -> None:
        self.db_path = db_path
        self.max_lsa_dim = max_lsa_dim
        init_jarvis_db(self.db_path)
        self._vocab: dict[str, int] = {}
        self._idf: np.ndarray | None = None
        self._proj: np.ndarray | None = None  # shape (V, k)
        self._lsa_dim: int = 0
        self._ensure_lsa_fitted()

    def _connect(self) -> sqlite3.Connection:
        return connect_jarvis_db(self.db_path)

    def upsert_file_chunks(self, file_path: str, chunks: list[TextChunk], rebuild_lsa: bool = True) -> int:
        conn = self._connect()
        try:
            conn.execute("DELETE FROM knowledge_chunks WHERE file_path = ?", (file_path,))
            now = utc_now_iso()
            for chunk in chunks:
                tags_str = " ".join(f"#{t}" for t in chunk.tags)
                conn.execute(
                    """
                    INSERT INTO knowledge_chunks (
                        file_path, chunk_index, heading, content, tags, mtime_ns, sha256, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chunk.file_path,
                        chunk.chunk_index,
                        chunk.heading,
                        chunk.content,
                        tags_str,
                        chunk.mtime_ns,
                        chunk.sha256,
                        now,
                    ),
                )
            conn.commit()
        finally:
            conn.close()

        if rebuild_lsa:
            self.rebuild_vectors()
        return len(chunks)

    def remove_file(self, file_path: str, rebuild_lsa: bool = True) -> int:
        conn = self._connect()
        try:
            cur = conn.execute("DELETE FROM knowledge_chunks WHERE file_path = ?", (file_path,))
            conn.commit()
            deleted = cur.rowcount
        finally:
            conn.close()
        if deleted > 0 and rebuild_lsa:
            self.rebuild_vectors()
        return deleted

    def rebuild_vectors(self) -> int:
        """Fit TF-IDF + NumPy truncated SVD across all chunks and persist BLOBs."""
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT id, heading, content, tags FROM knowledge_chunks ORDER BY id ASC"
            ).fetchall()
            if not rows:
                self._vocab = {}
                self._idf = None
                self._proj = None
                self._lsa_dim = 0
                return 0

            docs_tokens: list[list[str]] = []
            doc_freq: dict[str, int] = {}
            chunk_ids: list[int] = []

            for r in rows:
                chunk_ids.append(int(r["id"]))
                toks = _tokenize(f"{r['heading']} {r['content']} {r['tags']}")
                docs_tokens.append(toks)
                for term in set(toks):
                    doc_freq[term] = doc_freq.get(term, 0) + 1

            # Deterministic sorted vocabulary capped at 4096 most informative terms
            sorted_terms = sorted(doc_freq.items(), key=lambda kv: (-kv[1], kv[0]))[:4096]
            terms = sorted(t for t, _ in sorted_terms)
            if not terms:
                self._vocab = {}
                self._idf = None
                self._proj = None
                self._lsa_dim = 0
                return 0

            vocab = {t: idx for idx, t in enumerate(terms)}
            n_docs = len(docs_tokens)
            n_terms = len(terms)
            idf = np.array(
                [math.log((1.0 + n_docs) / (1.0 + doc_freq[t])) + 1.0 for t in terms],
                dtype=np.float64,
            )

            tf_mat = np.zeros((n_docs, n_terms), dtype=np.float64)
            for row_i, toks in enumerate(docs_tokens):
                if not toks:
                    continue
                counts: dict[int, int] = {}
                for tok in toks:
                    col = vocab.get(tok)
                    if col is not None:
                        counts[col] = counts.get(col, 0) + 1
                total = float(len(toks))
                for col, c in counts.items():
                    tf_mat[row_i, col] = (1.0 + math.log(c)) / max(1.0, math.log(1.0 + total))

            tfidf = tf_mat * idf[None, :]
            row_norms = np.linalg.norm(tfidf, axis=1, keepdims=True)
            tfidf = np.divide(
                tfidf,
                row_norms,
                out=np.zeros_like(tfidf),
                where=row_norms > 1e-9,
            )

            # Truncated SVD: tfidf = U @ diag(S) @ Vt
            _u, s, vt = np.linalg.svd(tfidf, full_matrices=False)
            k = max(1, min(self.max_lsa_dim, s.size, n_docs, n_terms))
            vt_k = vt[:k, :]

            # Project documents & queries into the same orthogonal SVD basis V_k.
            proj = vt_k.T
            doc_vecs = tfidf @ proj

            v_norms = np.linalg.norm(doc_vecs, axis=1, keepdims=True)
            doc_vecs = np.divide(
                doc_vecs,
                v_norms,
                out=np.zeros_like(doc_vecs),
                where=v_norms > 1e-9,
            ).astype(np.float32)

            self._vocab = vocab
            self._idf = idf
            self._proj = proj
            self._lsa_dim = k

            conn.execute("DELETE FROM knowledge_vectors")
            for idx, cid in enumerate(chunk_ids):
                blob = doc_vecs[idx].tobytes()
                conn.execute(
                    "INSERT INTO knowledge_vectors (chunk_id, dim, vector_blob) VALUES (?, ?, ?)",
                    (cid, k, blob),
                )
            conn.commit()
            return len(chunk_ids)
        finally:
            conn.close()

    def _ensure_lsa_fitted(self) -> None:
        if self._proj is not None:
            return
        conn = self._connect()
        try:
            count = conn.execute("SELECT COUNT(*) FROM knowledge_chunks").fetchone()[0]
        finally:
            conn.close()
        if count > 0:
            self.rebuild_vectors()

    def _encode_query(self, query: str) -> np.ndarray | None:
        self._ensure_lsa_fitted()
        if self._proj is None or self._idf is None or not self._vocab:
            return None
        toks = _tokenize(query)
        if not toks:
            return None
        counts: dict[int, int] = {}
        for tok in toks:
            col = self._vocab.get(tok)
            if col is not None:
                counts[col] = counts.get(col, 0) + 1
        if not counts:
            return None
        q_tf = np.zeros(len(self._vocab), dtype=np.float64)
        total = float(len(toks))
        for col, c in counts.items():
            q_tf[col] = (1.0 + math.log(c)) / max(1.0, math.log(1.0 + total))
        q_tfidf = q_tf * self._idf
        q_norm = float(np.linalg.norm(q_tfidf))
        if q_norm <= 1e-9:
            return None
        q_tfidf /= q_norm
        q_lsa = q_tfidf @ self._proj
        lsa_norm = float(np.linalg.norm(q_lsa))
        if lsa_norm <= 1e-9:
            return None
        return (q_lsa / lsa_norm).astype(np.float32)

    def search(self, query: str, top_k: int = 5, rrf_k: int = 60) -> list[dict[str, Any]]:
        """Hybrid BM25 (FTS5) + Dense SVD cosine search fused via RRF (k=60)."""
        q = query.strip()
        if not q:
            return []

        conn = self._connect()
        try:
            all_rows = conn.execute(
                "SELECT id, file_path, chunk_index, heading, content, tags, mtime_ns, sha256 FROM knowledge_chunks"
            ).fetchall()
            if not all_rows:
                return []

            chunk_map: dict[int, dict[str, Any]] = {
                int(r["id"]): {
                    "chunk_id": int(r["id"]),
                    "file_path": str(r["file_path"]),
                    "chunk_index": int(r["chunk_index"]),
                    "heading": str(r["heading"]),
                    "content": str(r["content"]),
                    "tags": [t.lstrip("#") for t in str(r["tags"]).split() if t.strip()],
                    "mtime_ns": int(r["mtime_ns"]),
                    "sha256": str(r["sha256"]),
                }
                for r in all_rows
            }

            # 1. BM25 lexical ranking via SQLite FTS5
            bm25_ranks: dict[int, int] = {}
            bm25_scores: dict[int, float] = {}
            fts_query = _sanitize_fts_query(q)
            if fts_query:
                try:
                    fts_rows = conn.execute(
                        """
                        SELECT kc.id AS chunk_id, bm25(knowledge_fts) AS bscore
                        FROM knowledge_fts
                        JOIN knowledge_chunks kc ON kc.id = knowledge_fts.rowid
                        WHERE knowledge_fts MATCH ?
                        ORDER BY bscore ASC
                        LIMIT 50
                        """,
                        (fts_query,),
                    ).fetchall()
                    for rank_i, fr in enumerate(fts_rows, start=1):
                        cid = int(fr["chunk_id"])
                        bm25_ranks[cid] = rank_i
                        bm25_scores[cid] = round(-float(fr["bscore"]), 4)
                except sqlite3.OperationalError:
                    pass

            # 2. Dense SVD semantic ranking from knowledge_vectors
            semantic_ranks: dict[int, int] = {}
            semantic_scores: dict[int, float] = {}
            q_vec = self._encode_query(q)
            if q_vec is not None:
                vec_rows = conn.execute(
                    "SELECT chunk_id, dim, vector_blob FROM knowledge_vectors"
                ).fetchall()
                scored_vecs: list[tuple[int, float]] = []
                for vr in vec_rows:
                    dim = int(vr["dim"])
                    if dim != q_vec.size:
                        continue
                    vec = np.frombuffer(vr["vector_blob"], dtype=np.float32)
                    if vec.size != dim:
                        continue
                    sim = float(np.dot(q_vec, vec))
                    scored_vecs.append((int(vr["chunk_id"]), sim))
                scored_vecs.sort(key=lambda x: x[1], reverse=True)
                for rank_i, (cid, sim) in enumerate(scored_vecs[:50], start=1):
                    if sim > 0.01:
                        semantic_ranks[cid] = rank_i
                        semantic_scores[cid] = round(sim, 4)

            # 3. Reciprocal Rank Fusion (k = 60)
            candidate_ids = set(bm25_ranks.keys()) | set(semantic_ranks.keys())
            if not candidate_ids:
                return []

            fused: list[tuple[int, float]] = []
            for cid in candidate_ids:
                score = 0.0
                if cid in bm25_ranks:
                    score += 1.0 / (rrf_k + bm25_ranks[cid])
                if cid in semantic_ranks:
                    score += 1.0 / (rrf_k + semantic_ranks[cid])
                fused.append((cid, score))

            fused.sort(key=lambda x: (-x[1], -bm25_scores.get(x[0], 0.0), -semantic_scores.get(x[0], 0.0)))

            results: list[dict[str, Any]] = []
            for cid, rrf_score in fused[: max(1, int(top_k))]:
                item = dict(chunk_map[cid])
                item["score"] = round(rrf_score, 6)
                item["bm25_rank"] = bm25_ranks.get(cid)
                item["bm25_score"] = bm25_scores.get(cid, 0.0)
                item["semantic_rank"] = semantic_ranks.get(cid)
                item["semantic_score"] = semantic_scores.get(cid, 0.0)
                results.append(item)
            return results
        finally:
            conn.close()

    def get_stats(self) -> dict[str, Any]:
        conn = self._connect()
        try:
            files = conn.execute("SELECT COUNT(DISTINCT file_path) FROM knowledge_chunks").fetchone()[0]
            chunks = conn.execute("SELECT COUNT(*) FROM knowledge_chunks").fetchone()[0]
            vectors = conn.execute("SELECT COUNT(*) FROM knowledge_vectors").fetchone()[0]
            links = conn.execute("SELECT COUNT(*) FROM knowledge_links").fetchone()[0]
            return {
                "files_count": int(files),
                "chunks_count": int(chunks),
                "vectors_count": int(vectors),
                "links_count": int(links),
                "lsa_dim": self._lsa_dim,
            }
        finally:
            conn.close()
