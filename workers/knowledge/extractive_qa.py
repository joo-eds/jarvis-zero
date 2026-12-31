"""Zero-LLM TextRank + query-overlap extractive QA with inline [1], [2] citations."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

import numpy as np

from workers.knowledge.retriever import HybridRetriever, _tokenize

SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")


def _split_sentences(text: str) -> list[str]:
    raw = SENTENCE_SPLIT_RE.split(text.strip())
    out: list[str] = []
    for s in raw:
        clean = " ".join(s.split()).strip()
        if len(clean) >= 15:
            out.append(clean)
    if not out and text.strip():
        out.append(" ".join(text.split()).strip())
    return out


def _locate_snippet_lines(file_path: str, snippet: str) -> str:
    p = Path(file_path)
    if not p.is_file():
        return "L1"
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except Exception:
        return "L1"
    probe = " ".join(snippet.split()[:5]).lower()
    if not probe:
        return "L1"
    for idx, line in enumerate(lines, start=1):
        if probe in " ".join(line.split()).lower():
            return f"L{idx}"
    # Fallback: match first 2-3 words
    words = [w.lower() for w in snippet.split()[:3] if len(w) >= 3]
    if words:
        for idx, line in enumerate(lines, start=1):
            low = line.lower()
            if all(w in low for w in words):
                return f"L{idx}"
    return "L1"


def _jaccard_tokens(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


class ExtractiveQA:
    """Zero-LLM extractive question answering with TextRank + query overlap & citations."""

    def __init__(self, retriever: HybridRetriever) -> None:
        self.retriever = retriever

    def answer(self, question: str, top_k_chunks: int = 6, max_sentences: int = 3) -> dict[str, Any]:
        q = question.strip()
        if not q:
            return {
                "question": question,
                "answer": "Pertanyaan kosong.",
                "citations": [],
                "found": False,
            }

        chunks = self.retriever.search(q, top_k=top_k_chunks)
        if not chunks:
            return {
                "question": question,
                "answer": "Tidak ditemukan informasi yang relevan di Vault.",
                "citations": [],
                "found": False,
            }

        q_tokens = set(_tokenize(q))
        candidates: list[dict[str, Any]] = []
        for c_rank, chunk in enumerate(chunks):
            sents = _split_sentences(chunk["content"])
            for s_idx, sent in enumerate(sents):
                s_tokens = set(_tokenize(sent))
                if not s_tokens:
                    continue
                overlap = len(q_tokens & s_tokens) / max(1, len(q_tokens))
                # Substring / prefix bonus for morphological stems
                prefix_hits = sum(
                    1
                    for qt in q_tokens
                    if any(st.startswith(qt[:4]) or qt.startswith(st[:4]) for st in s_tokens if len(st) >= 4 and len(qt) >= 4)
                )
                prefix_score = prefix_hits / max(1, len(q_tokens))
                pos_weight = 1.0 / (1.0 + 0.12 * s_idx)
                chunk_prior = 1.0 / (1.0 + 0.35 * c_rank)
                candidates.append(
                    {
                        "sentence": sent,
                        "tokens": s_tokens,
                        "chunk": chunk,
                        "overlap": overlap,
                        "prefix_score": prefix_score,
                        "pos_weight": pos_weight,
                        "chunk_prior": chunk_prior,
                    }
                )

        if not candidates:
            return {
                "question": question,
                "answer": "Tidak ditemukan kalimat relevan pada dokumen yang cocok.",
                "citations": [],
                "found": False,
            }

        # Build TextRank similarity matrix among candidate sentences (up to 45 sentences)
        pool = candidates[:45]
        n = len(pool)
        sim_mat = np.zeros((n, n), dtype=np.float64)
        for i in range(n):
            ti = pool[i]["tokens"]
            for j in range(i + 1, n):
                tj = pool[j]["tokens"]
                inter = len(ti & tj)
                if inter > 0:
                    w = inter / (math.log(len(ti) + 2.0) + math.log(len(tj) + 2.0))
                    sim_mat[i, j] = w
                    sim_mat[j, i] = w

        row_sums = sim_mat.sum(axis=1, keepdims=True)
        trans = np.where(row_sums > 1e-9, sim_mat / np.maximum(row_sums, 1e-9), 0.0)
        ranks = np.ones(n, dtype=np.float64) / max(1, n)
        damping = 0.85
        for _ in range(15):
            ranks = (1.0 - damping) / max(1, n) + damping * (trans.T @ ranks)

        if np.max(ranks) > 0:
            ranks = ranks / np.max(ranks)

        for idx, item in enumerate(pool):
            lexical = 0.55 * item["overlap"] + 0.20 * item["prefix_score"]
            semantic_bonus = 0.15 * float(item["chunk"].get("semantic_score", 0.0))
            tr_bonus = 0.15 * float(ranks[idx])
            item["final_score"] = (lexical + tr_bonus + semantic_bonus) * item["chunk_prior"] * (0.85 + 0.15 * item["pos_weight"])

        pool.sort(key=lambda x: x["final_score"], reverse=True)

        # Require meaningful relevance so completely unrelated questions don't hallucinate citations.
        best_overlap = max(p["overlap"] for p in pool)
        best_semantic = max(float(p["chunk"].get("semantic_score", 0.0)) for p in pool)
        if best_overlap == 0.0 and best_semantic < 0.20:
            return {
                "question": question,
                "answer": "Tidak ditemukan informasi yang cukup relevan di Vault untuk pertanyaan tersebut.",
                "citations": [],
                "found": False,
            }

        selected: list[dict[str, Any]] = []
        for item in pool:
            if len(selected) >= max_sentences:
                break
            if any(_jaccard_tokens(item["tokens"], s["tokens"]) >= 0.72 for s in selected):
                continue
            if item["overlap"] == 0.0 and float(item["chunk"].get("semantic_score", 0.0)) < 0.22:
                continue
            selected.append(item)

        if not selected:
            selected = [pool[0]]

        citations: list[dict[str, Any]] = []
        source_to_idx: dict[tuple[str, int], int] = {}
        answer_parts: list[str] = []

        for item in selected:
            ch = item["chunk"]
            key = (ch["file_path"], int(ch["chunk_index"]))
            if key not in source_to_idx:
                cit_idx = len(citations) + 1
                source_to_idx[key] = cit_idx
                line_ref = _locate_snippet_lines(ch["file_path"], item["sentence"])
                citations.append(
                    {
                        "index": cit_idx,
                        "file_path": ch["file_path"],
                        "heading": ch["heading"],
                        "chunk_index": ch["chunk_index"],
                        "line_ref": line_ref,
                        "snippet": item["sentence"][:240],
                        "score": round(float(item["final_score"]), 4),
                    }
                )
            else:
                cit_idx = source_to_idx[key]
            sent_text = item["sentence"].rstrip(".")
            answer_parts.append(f"{sent_text} [{cit_idx}].")

        return {
            "question": question,
            "answer": " ".join(answer_parts),
            "citations": citations,
            "found": True,
        }
