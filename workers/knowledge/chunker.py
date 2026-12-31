"""Semantic file chunker (~350-word overlapping chunks with heading, line/page range, and #tags)."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SUPPORTED_EXTENSIONS = {".md", ".txt", ".pdf", ".docx", ".csv", ".json"}
TAG_RE = re.compile(r"(?:^|(?<=\s))#([A-Za-z][A-Za-z0-9_-]{1,48})")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


@dataclass(frozen=True)
class TextChunk:
    file_path: str
    chunk_index: int
    heading: str
    content: str
    tags: list[str] = field(default_factory=list)
    line_start: int = 1
    line_end: int = 1
    page_start: int | None = None
    page_end: int | None = None
    mtime_ns: int = 0
    sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "chunk_index": self.chunk_index,
            "heading": self.heading,
            "content": self.content,
            "tags": list(self.tags),
            "line_start": self.line_start,
            "line_end": self.line_end,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "mtime_ns": self.mtime_ns,
            "sha256": self.sha256,
        }


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            buf = f.read(65536)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def extract_tags(text: str) -> list[str]:
    seen: set[str] = set()
    tags: list[str] = []
    for m in TAG_RE.finditer(text):
        t = m.group(1).lower()
        if t not in seen:
            seen.add(t)
            tags.append(t)
    return tags


def _chunk_word_units(
    units: list[tuple[str, str, int, int | None]],
    file_path: str,
    mtime_ns: int,
    sha256: str,
    global_tags: list[str],
    target_words: int = 350,
    overlap_words: int = 60,
) -> list[TextChunk]:
    """Build ~target_words overlapping chunks from (word, heading, line_no, page_no) units."""
    if not units:
        return []

    target = max(40, int(target_words))
    overlap = max(0, min(target - 10, int(overlap_words)))
    step = max(1, target - overlap)

    chunks: list[TextChunk] = []
    n = len(units)
    start = 0
    chunk_idx = 0
    while start < n:
        end = min(n, start + target)
        slice_units = units[start:end]
        content = " ".join(u[0] for u in slice_units).strip()
        if content:
            heading = ""
            for u in slice_units:
                if u[1]:
                    heading = u[1]
                    break
            if not heading:
                heading = slice_units[-1][1]
            line_start = slice_units[0][2]
            line_end = slice_units[-1][2]
            pages = [u[3] for u in slice_units if u[3] is not None]
            page_start = min(pages) if pages else None
            page_end = max(pages) if pages else None
            local_tags = extract_tags(content)
            merged_tags = list(dict.fromkeys([*global_tags, *local_tags]))
            chunks.append(
                TextChunk(
                    file_path=file_path,
                    chunk_index=chunk_idx,
                    heading=heading,
                    content=content,
                    tags=merged_tags,
                    line_start=line_start,
                    line_end=line_end,
                    page_start=page_start,
                    page_end=page_end,
                    mtime_ns=mtime_ns,
                    sha256=sha256,
                )
            )
            chunk_idx += 1
        if end >= n:
            break
        start += step
    return chunks


def _extract_units_markdown_or_text(text: str, default_heading: str) -> tuple[list[tuple[str, str, int, int | None]], list[str]]:
    units: list[tuple[str, str, int, int | None]] = []
    current_heading = default_heading
    all_tags = extract_tags(text)
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        m = HEADING_RE.match(line)
        if m:
            current_heading = m.group(2).strip()
        for word in line.split():
            units.append((word, current_heading, line_no, None))
    return units, all_tags


def _extract_units_pdf(path: Path) -> tuple[list[tuple[str, str, int, int | None]], list[str]]:
    import fitz  # type: ignore[import-not-found]  # lazy import for RAM budget

    units: list[tuple[str, str, int, int | None]] = []
    full_text_parts: list[str] = []
    doc = fitz.open(str(path))
    try:
        line_counter = 1
        for page_idx, page in enumerate(doc, start=1):
            page_text = page.get_text("text") or ""
            full_text_parts.append(page_text)
            heading = f"Page {page_idx}"
            for raw_line in page_text.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                for word in line.split():
                    units.append((word, heading, line_counter, page_idx))
                line_counter += 1
    finally:
        doc.close()
    return units, extract_tags("\n".join(full_text_parts))


def _extract_units_docx(path: Path, default_heading: str) -> tuple[list[tuple[str, str, int, int | None]], list[str]]:
    import docx  # type: ignore[import-not-found]  # lazy import for RAM budget

    document = docx.Document(str(path))
    units: list[tuple[str, str, int, int | None]] = []
    all_lines: list[str] = []
    current_heading = default_heading
    line_no = 1

    for para in document.paragraphs:
        text = (para.text or "").strip()
        if not text:
            continue
        all_lines.append(text)
        style_name = str(getattr(para.style, "name", "") or "").lower()
        if "heading" in style_name or "title" in style_name:
            current_heading = text
        for word in text.split():
            units.append((word, current_heading, line_no, None))
        line_no += 1

    for table in document.tables:
        for row in table.rows:
            row_txt = " | ".join((cell.text or "").strip() for cell in row.cells).strip()
            if not row_txt:
                continue
            all_lines.append(row_txt)
            for word in row_txt.split():
                units.append((word, current_heading, line_no, None))
            line_no += 1

    return units, extract_tags("\n".join(all_lines))


def _extract_units_csv(text: str, default_heading: str) -> tuple[list[tuple[str, str, int, int | None]], list[str]]:
    units: list[tuple[str, str, int, int | None]] = []
    reader = csv.reader(io.StringIO(text))
    headers: list[str] = []
    for row_idx, row in enumerate(reader, start=1):
        cleaned = [c.strip() for c in row]
        if not any(cleaned):
            continue
        if row_idx == 1:
            headers = cleaned
            line = "Columns: " + ", ".join(cleaned)
        elif headers and len(headers) == len(cleaned):
            line = "; ".join(f"{h}: {v}" for h, v in zip(headers, cleaned) if v)
        else:
            line = ", ".join(cleaned)
        for word in line.split():
            units.append((word, default_heading, row_idx, None))
    return units, extract_tags(text)


def _extract_units_json(text: str, default_heading: str) -> tuple[list[tuple[str, str, int, int | None]], list[str]]:
    units: list[tuple[str, str, int, int | None]] = []
    try:
        obj = json.loads(text)
        formatted = json.dumps(obj, indent=2, ensure_ascii=False)
    except json.JSONDecodeError:
        formatted = text
    for line_no, raw_line in enumerate(formatted.splitlines(), start=1):
        clean = raw_line.strip().strip("{},[]\"")
        if not clean:
            continue
        for word in clean.split():
            units.append((word, default_heading, line_no, None))
    return units, extract_tags(formatted)


def chunk_file(
    path: Path,
    target_words: int = 350,
    overlap_words: int = 60,
) -> list[TextChunk]:
    """Read and split a supported file into overlapping semantic TextChunks."""
    resolved = path.resolve()
    ext = resolved.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS or not resolved.is_file():
        return []

    stat = resolved.stat()
    mtime_ns = int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1e9)))
    sha256 = compute_sha256(resolved)
    default_heading = resolved.stem

    if ext in {".md", ".txt"}:
        text = resolved.read_text(encoding="utf-8", errors="replace")
        units, global_tags = _extract_units_markdown_or_text(text, default_heading)
    elif ext == ".pdf":
        units, global_tags = _extract_units_pdf(resolved)
    elif ext == ".docx":
        units, global_tags = _extract_units_docx(resolved, default_heading)
    elif ext == ".csv":
        text = resolved.read_text(encoding="utf-8", errors="replace")
        units, global_tags = _extract_units_csv(text, default_heading)
    elif ext == ".json":
        text = resolved.read_text(encoding="utf-8", errors="replace")
        units, global_tags = _extract_units_json(text, default_heading)
    else:
        return []

    return _chunk_word_units(
        units=units,
        file_path=str(resolved),
        mtime_ns=mtime_ns,
        sha256=sha256,
        global_tags=global_tags,
        target_words=target_words,
        overlap_words=overlap_words,
    )


def extract_plain_text(path: Path) -> str:
    """Extract normalized full text for graph/duplicate analysis."""
    chunks = chunk_file(path, target_words=100000, overlap_words=0)
    return "\n".join(c.content for c in chunks)
