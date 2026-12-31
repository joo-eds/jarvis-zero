"""Zero-LLM 'Ask File' analyzer supporting text, CSV, JSON, code, PDF, DOCX, and images."""

from __future__ import annotations

import csv
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff"}
_TEXT_EXTS = {
    ".txt",
    ".md",
    ".csv",
    ".json",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".rs",
    ".toml",
    ".yaml",
    ".yml",
    ".ini",
    ".log",
    ".html",
    ".css",
    ".sql",
}

_STOPWORDS = frozenset(
    {
        # English
        "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
        "have", "has", "had", "not", "but", "can", "will", "into", "about", "your",
        "they", "their", "them", "been", "being", "also", "more", "than", "then",
        "what", "when", "where", "which", "who", "how", "all", "any", "each", "use",
        # Indonesian
        "yang", "dan", "untuk", "dengan", "dari", "pada", "ini", "itu", "atau",
        "adalah", "akan", "tidak", "bisa", "juga", "dalam", "ada", "oleh", "ke",
        "di", "sebagai", "sudah", "belum", "saat", "karena", "agar", "jika", "kami",
        "kita", "anda", "mereka", "nya", "tersebut", "lain", "lebih",
    }
)


def compute_tfidf_keywords(text: str, top_k: int = 8) -> list[dict[str, Any]]:
    """Compute top-K TF-IDF keywords using pure stdlib/NumPy over document segments."""
    if not text or not text.strip():
        return []

    import numpy as np

    segments = [seg.strip() for seg in re.split(r"\n\s*\n|\r?\n", text) if seg.strip()]
    if not segments:
        return []

    tokenized_docs: list[list[str]] = []
    for seg in segments:
        tokens = [
            tok.lower()
            for tok in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", seg)
            if tok.lower() not in _STOPWORDS
        ]
        if tokens:
            tokenized_docs.append(tokens)

    if not tokenized_docs:
        return []

    vocab: dict[str, int] = {}
    doc_freq: Counter[str] = Counter()
    total_tf: Counter[str] = Counter()

    for tokens in tokenized_docs:
        unique_tokens = set(tokens)
        for tok in unique_tokens:
            doc_freq[tok] += 1
            if tok not in vocab:
                vocab[tok] = len(vocab)
        total_tf.update(tokens)

    n_docs = len(tokenized_docs)
    terms = list(vocab.keys())
    if not terms:
        return []

    tf_vec = np.array([float(total_tf[t]) for t in terms], dtype=np.float64)
    tf_norm = tf_vec / max(1.0, float(tf_vec.sum()))
    idf_vec = np.array(
        [math.log((1.0 + n_docs) / (1.0 + doc_freq[t])) + 1.0 for t in terms],
        dtype=np.float64,
    )
    scores = tf_norm * idf_vec

    # Slightly favor terms appearing multiple times over singletons when n_docs == 1
    order = np.argsort(-scores)[: max(1, int(top_k))]
    return [
        {"term": terms[int(idx)], "score": round(float(scores[int(idx)]), 4)}
        for idx in order
    ]


def _extract_pdf(path: Path) -> tuple[str, int]:
    import fitz  # type: ignore[import-untyped]

    doc = fitz.open(str(path))
    try:
        pages_text = [page.get_text("text") for page in doc]
        return "\n".join(pages_text), len(doc)
    finally:
        doc.close()


def _extract_docx(path: Path) -> str:
    import docx  # type: ignore[import-untyped]

    document = docx.Document(str(path))
    parts: list[str] = [p.text for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _extract_image_meta(path: Path) -> dict[str, Any]:
    from PIL import Image

    with Image.open(path) as img:
        width, height = img.size
        meta: dict[str, Any] = {
            "dimensions": {"width": int(width), "height": int(height)},
            "format": img.format,
            "mode": img.mode,
        }
        exif_summary: dict[str, str] = {}
        try:
            exif = img.getexif()
            for k, v in list(exif.items())[:12]:
                exif_summary[str(k)] = str(v)[:120]
        except Exception:
            pass
        meta["exif"] = exif_summary
        return meta


class AskFileAnalyzer:
    def analyze(
        self,
        path: str | Path,
        search_pattern: str | None = None,
        top_k_keywords: int = 8,
        preview_chars: int = 1200,
    ) -> dict[str, Any]:
        target = Path(path).expanduser()
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"File not found: {target}")

        ext = target.suffix.lower()
        size_bytes = target.stat().st_size
        pages: int | None = None
        image_meta: dict[str, Any] | None = None
        extracted_text = ""

        if ext in _IMAGE_EXTS:
            file_type = "image"
            image_meta = _extract_image_meta(target)
            dims = image_meta["dimensions"]
            preview = f"Image {image_meta['format']} {dims['width']}x{dims['height']} ({image_meta['mode']})"
        elif ext == ".pdf":
            file_type = "pdf"
            extracted_text, pages = _extract_pdf(target)
            preview = extracted_text[:preview_chars]
        elif ext == ".docx":
            file_type = "docx"
            extracted_text = _extract_docx(target)
            preview = extracted_text[:preview_chars]
        elif ext == ".json":
            file_type = "json"
            raw = target.read_text(encoding="utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
                extracted_text = json.dumps(parsed, indent=2, ensure_ascii=False)
            except json.JSONDecodeError:
                extracted_text = raw
            preview = extracted_text[:preview_chars]
        elif ext == ".csv":
            file_type = "csv"
            raw = target.read_text(encoding="utf-8", errors="replace")
            rows = list(csv.reader(raw.splitlines()))
            extracted_text = "\n".join(" | ".join(r) for r in rows)
            preview = extracted_text[:preview_chars]
        else:
            file_type = "text" if ext in _TEXT_EXTS else (ext.lstrip(".") or "binary_text")
            extracted_text = target.read_text(encoding="utf-8", errors="replace")
            preview = extracted_text[:preview_chars]

        lines_list = extracted_text.splitlines() if extracted_text else []
        words_count = len(re.findall(r"\S+", extracted_text)) if extracted_text else 0

        matches: list[dict[str, Any]] = []
        if search_pattern and extracted_text:
            try:
                compiled = re.compile(search_pattern, re.IGNORECASE)
            except re.error as exc:
                raise ValueError(f"Invalid regex search_pattern: {exc}") from exc
            for idx, line in enumerate(lines_list, start=1):
                for m in compiled.finditer(line):
                    matches.append(
                        {
                            "line": idx,
                            "text": line[:240],
                            "match": m.group(0),
                            "start": m.start(),
                            "end": m.end(),
                        }
                    )
                    if len(matches) >= 100:
                        break
                if len(matches) >= 100:
                    break

        keywords = compute_tfidf_keywords(extracted_text, top_k=top_k_keywords) if extracted_text else []

        result: dict[str, Any] = {
            "file_path": str(target),
            "name": target.name,
            "extension": ext,
            "file_type": file_type,
            "size_bytes": int(size_bytes),
            "lines": len(lines_list),
            "words": words_count,
            "chars": len(extracted_text),
            "pages": pages,
            "dimensions": image_meta["dimensions"] if image_meta else None,
            "image_meta": image_meta,
            "preview": preview,
            "matches": matches,
            "match_count": len(matches),
            "keywords": keywords,
        }
        return result
