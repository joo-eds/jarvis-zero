"""Local Zero-LLM Semantic NLU: Self-Learning corrections + optional ONNX multilingual embeddings."""

from __future__ import annotations

import ctypes
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

import numpy as np

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso
from workers.common.rpc import log_stderr
from workers.stt_parser.model_manager import find_embedding_model_dir
from workers.stt_parser.normalizer import normalize_colloquial


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _available_commit_gb() -> float | None:
    """Return available Windows commit/pagefile memory in GB, or None if unavailable."""
    if sys.platform != "win32":
        return None
    try:
        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return round(stat.ullAvailPageFile / float(1024**3), 2)
    except Exception:  # noqa: BLE001
        return None
    return None


class CorrectionMemory:
    """SQLite-backed self-learning mapping of user-corrected phrases -> intent + slots."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else None
        if self.db_path is not None:
            init_jarvis_db(self.db_path)

    def _norm(self, phrase: str) -> str:
        return normalize_colloquial(phrase)

    def learn(
        self,
        phrase: str,
        target_intent: str,
        target_slots: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean = phrase.strip()
        if not clean or not target_intent.strip():
            raise ValueError("phrase and target_intent are required")
        norm = self._norm(clean)
        slots_json = json.dumps(target_slots or {})
        now = utc_now_iso()
        if self.db_path is None:
            return {"phrase": clean, "normalized_phrase": norm, "target_intent": target_intent, "target_slots": target_slots or {}}

        conn = connect_jarvis_db(self.db_path)
        try:
            conn.execute(
                """
                INSERT INTO nlu_corrections (phrase, normalized_phrase, target_intent, target_slots_json, hit_count, updated_at)
                VALUES (?, ?, ?, ?, 1, ?)
                ON CONFLICT(phrase) DO UPDATE SET
                    normalized_phrase = excluded.normalized_phrase,
                    target_intent = excluded.target_intent,
                    target_slots_json = excluded.target_slots_json,
                    hit_count = nlu_corrections.hit_count + 1,
                    updated_at = excluded.updated_at
                """,
                (clean, norm, target_intent.strip(), slots_json, now),
            )
            conn.commit()
            row = conn.execute(
                "SELECT id, phrase, normalized_phrase, target_intent, target_slots_json, hit_count, updated_at FROM nlu_corrections WHERE phrase = ?",
                (clean,),
            ).fetchone()
            return self._row_to_dict(row) if row else {}
        finally:
            conn.close()

    def lookup(self, text: str) -> dict[str, Any] | None:
        if self.db_path is None or not self.db_path.exists():
            return None
        norm = self._norm(text)
        raw = text.strip().lower()
        if not norm and not raw:
            return None

        conn = connect_jarvis_db(self.db_path)
        try:
            row = conn.execute(
                """
                SELECT id, phrase, normalized_phrase, target_intent, target_slots_json, hit_count, updated_at
                FROM nlu_corrections
                WHERE lower(phrase) = ? OR normalized_phrase = ?
                ORDER BY hit_count DESC, updated_at DESC
                LIMIT 1
                """,
                (raw, norm),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE nlu_corrections SET hit_count = hit_count + 1, updated_at = ? WHERE id = ?",
                (utc_now_iso(), row["id"]),
            )
            conn.commit()
            return self._row_to_dict(row)
        except Exception as exc:  # noqa: BLE001
            log_stderr(f"CorrectionMemory lookup failed: {exc}", worker="stt_parser")
            return None
        finally:
            conn.close()

    def list_all(self, limit: int = 50) -> list[dict[str, Any]]:
        if self.db_path is None or not self.db_path.exists():
            return []
        conn = connect_jarvis_db(self.db_path)
        try:
            rows = conn.execute(
                "SELECT id, phrase, normalized_phrase, target_intent, target_slots_json, hit_count, updated_at FROM nlu_corrections ORDER BY updated_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            return [self._row_to_dict(r) for r in rows]
        finally:
            conn.close()

    def delete(self, correction_id: int) -> bool:
        if self.db_path is None or not self.db_path.exists():
            return False
        conn = connect_jarvis_db(self.db_path)
        try:
            cur = conn.execute("DELETE FROM nlu_corrections WHERE id = ?", (int(correction_id),))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    @staticmethod
    def _row_to_dict(row: Any) -> dict[str, Any]:
        try:
            slots = json.loads(row["target_slots_json"] or "{}")
        except Exception:  # noqa: BLE001
            slots = {}
        return {
            "id": int(row["id"]),
            "phrase": str(row["phrase"]),
            "normalized_phrase": str(row["normalized_phrase"]),
            "target_intent": str(row["target_intent"]),
            "target_slots": slots,
            "hit_count": int(row["hit_count"]),
            "updated_at": str(row["updated_at"]),
        }


class OnnxSemanticMatcher:
    """Optional offline multilingual sentence-embedding matcher (non-LLM ONNX)."""

    MAX_SAMPLES_PER_INTENT = 4
    BATCH_SIZE = 8
    MIN_COMMIT_GB = 1.6
    CACHE_FILENAME = "intent_centroids_v4.npz"

    def __init__(self, models_dir: Path | None = None) -> None:
        self.models_dir = models_dir
        self._session: Any = None
        self._tokenizer: Any = None
        self._intent_labels: list[str] = []
        self._intent_matrix: np.ndarray = np.zeros((0, 0), dtype=np.float32)
        self.ready = False

    def _select_representative_phrases(
        self, phrases: list[tuple[str, str]]
    ) -> tuple[list[tuple[str, str]], str]:
        by_intent: dict[str, list[str]] = {}
        seen: dict[str, set[str]] = {}
        for phrase, intent in phrases:
            clean = " ".join(str(phrase).strip().split())
            if not clean:
                continue
            key = clean.lower()
            intent_seen = seen.setdefault(intent, set())
            if key in intent_seen:
                continue
            intent_seen.add(key)
            by_intent.setdefault(intent, []).append(clean)

        selected: list[tuple[str, str]] = []
        hasher = hashlib.sha256()
        for intent in sorted(by_intent.keys()):
            # Pick shortest representative phrases (<= MAX_SAMPLES_PER_INTENT) for low-RAM embedding
            cands = sorted(by_intent[intent], key=lambda s: (len(s), s.lower()))[: self.MAX_SAMPLES_PER_INTENT]
            for text in cands:
                selected.append((text, intent))
                hasher.update(f"{intent}\0{text}\n".encode("utf-8"))
        return selected, hasher.hexdigest()

    def load_if_available(self, phrases: list[tuple[str, str]]) -> bool:
        model_dir = find_embedding_model_dir(self.models_dir)
        if model_dir is None:
            self.ready = False
            return False

        avail_commit = _available_commit_gb()
        if avail_commit is not None and avail_commit < self.MIN_COMMIT_GB:
            log_stderr(
                f"Skipping ONNX semantic matcher (avail commit {avail_commit:.2f} GB < {self.MIN_COMMIT_GB:.2f} GB); "
                "TF-IDF + RapidFuzz active",
                worker="stt_parser",
            )
            self.ready = False
            return False

        onnx_path = model_dir / "model_quantized.onnx"
        if not onnx_path.exists():
            onnx_path = model_dir / "onnx" / "model_quantized.onnx"
        if not onnx_path.exists():
            onnx_path = model_dir / "model.onnx"
        tok_path = model_dir / "tokenizer.json"
        if not onnx_path.exists() or not tok_path.exists():
            self.ready = False
            return False

        try:
            import onnxruntime as ort  # type: ignore[import-not-found]
            from tokenizers import Tokenizer  # type: ignore[import-not-found]

            ort.set_default_logger_severity(3)
            opts = ort.SessionOptions()
            opts.inter_op_num_threads = 1
            opts.intra_op_num_threads = 1
            opts.enable_mem_pattern = False
            opts.enable_cpu_mem_arena = False
            self._session = ort.InferenceSession(
                str(onnx_path),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            self._tokenizer = Tokenizer.from_file(str(tok_path))
            self._tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
            self._tokenizer.enable_truncation(max_length=64)

            selected, dataset_sig = self._select_representative_phrases(phrases)
            if not selected:
                self.ready = False
                return False

            cache_path = model_dir / self.CACHE_FILENAME
            if cache_path.exists():
                try:
                    cached = np.load(cache_path, allow_pickle=False)
                    if str(cached["sig"].item()) == dataset_sig:
                        self._intent_labels = [str(x) for x in cached["labels"].tolist()]
                        self._intent_matrix = np.asarray(cached["matrix"], dtype=np.float32)
                        self.ready = self._intent_matrix.size > 0 and len(self._intent_labels) > 0
                        if self.ready:
                            log_stderr(
                                f"ONNX semantic matcher ready from cache ({len(self._intent_labels)} intents)",
                                worker="stt_parser",
                            )
                            return True
                except Exception as cache_exc:  # noqa: BLE001
                    log_stderr(f"ONNX centroid cache ignored ({cache_exc})", worker="stt_parser")

            texts = [p for p, _ in selected]
            labels = [lbl for _, lbl in selected]
            vec_chunks: list[np.ndarray] = []
            for start in range(0, len(texts), self.BATCH_SIZE):
                vec_chunks.append(self._encode_batch(texts[start : start + self.BATCH_SIZE]))
            vecs = np.vstack(vec_chunks) if vec_chunks else np.zeros((0, 0), dtype=np.float32)

            by_intent: dict[str, list[np.ndarray]] = {}
            for lbl, v in zip(labels, vecs):
                by_intent.setdefault(lbl, []).append(v)

            self._intent_labels = sorted(by_intent.keys())
            centroids: list[np.ndarray] = []
            for lbl in self._intent_labels:
                c = np.mean(np.vstack(by_intent[lbl]), axis=0)
                norm = float(np.linalg.norm(c))
                if norm > 1e-9:
                    c /= norm
                centroids.append(c.astype(np.float32))
            self._intent_matrix = np.vstack(centroids) if centroids else np.zeros((0, 0), dtype=np.float32)
            self.ready = self._intent_matrix.size > 0

            if self.ready:
                try:
                    np.savez(
                        cache_path,
                        sig=np.array(dataset_sig),
                        labels=np.array(self._intent_labels),
                        matrix=self._intent_matrix,
                    )
                except Exception as save_exc:  # noqa: BLE001
                    log_stderr(f"ONNX centroid cache write skipped: {save_exc}", worker="stt_parser")
                log_stderr(
                    f"ONNX semantic matcher ready ({len(self._intent_labels)} intents, {len(texts)} samples)",
                    worker="stt_parser",
                )
            return self.ready
        except Exception as exc:  # noqa: BLE001
            log_stderr(f"ONNX semantic matcher unavailable: {exc}", worker="stt_parser")
            self.ready = False
            return False

    def _encode_batch(self, texts: list[str]) -> np.ndarray:
        encodings = self._tokenizer.encode_batch(texts)
        input_ids = np.array([e.ids for e in encodings], dtype=np.int64)
        attention_mask = np.array([e.attention_mask for e in encodings], dtype=np.int64)
        input_names = {inp.name for inp in self._session.get_inputs()}
        feeds: dict[str, np.ndarray] = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
        }
        if "token_type_ids" in input_names:
            feeds["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)
        out = self._session.run(None, feeds)[0]
        # Mean pool over tokens weighted by attention mask
        mask = attention_mask[:, :, None].astype(np.float32)
        pooled = np.sum(out * mask, axis=1) / np.maximum(np.sum(mask, axis=1), 1e-6)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return (pooled / norms).astype(np.float32)

    def rank(self, text: str, top_k: int = 3) -> list[tuple[str, float]]:
        if not self.ready or not text.strip() or self._session is None or self._tokenizer is None:
            return []
        try:
            vec = self._encode_batch([text])[0]
            scores = self._intent_matrix @ vec
            idxs = np.argsort(-scores)[:top_k]
            return [(self._intent_labels[int(i)], float(max(0.0, min(1.0, scores[int(i)])))) for i in idxs]
        except Exception as exc:  # noqa: BLE001
            log_stderr(f"ONNX semantic rank failed: {exc}", worker="stt_parser")
            return []


def detect_math_expression(text: str) -> str | None:
    """Detect natural ID/EN arithmetic expression even without explicit 'hitung' prefix."""
    t = text.strip().lower()
    # Replace spoken operators carefully
    t = re.sub(r"^(?:berapa(?:\s+hasil(?:nya)?)?|what\s+is|hitung(?:kan|in)?|calculate|calc)\s+", "", t).strip(" ?")
    t = re.sub(r"\b(?:persen\s+dari|percent\s+of|%\s+of)\b", "* 0.01 *", t)
    t = re.sub(r"\b(?:ditambah|tambah|plus)\b", "+", t)
    t = re.sub(r"\b(?:dikurang(?:i)?|kurang|minus)\b", "-", t)
    t = re.sub(r"\b(?:dikali|kali|times|x)\b", "*", t)
    t = re.sub(r"\b(?:dibagi|bagi|divided\s+by)\b", "/", t)
    t = re.sub(r"\s+", " ", t).strip()
    if re.fullmatch(r"[\d\s.,()+\-*/^%]+", t) and re.search(r"[+\-*/^%]", t) and re.search(r"\d", t):
        return t.replace(",", ".")
    return None
