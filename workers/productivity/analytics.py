"""Phase 4 lightweight local analytics toolkit (CSV/Excel, text, JSON, diff, file hash)."""

from __future__ import annotations

import csv
import difflib
import hashlib
import io
import json
import math
import re
import statistics
from collections import Counter
from pathlib import Path
from typing import Any


def _to_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if math.isfinite(val) else None
    text = str(raw).strip()
    if not text:
        return None
    try:
        val = float(text)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def _build_histogram_bins(values: list[float], num_bins: int = 8) -> list[dict[str, Any]]:
    if not values:
        return []
    lo = min(values)
    hi = max(values)
    if hi == lo:
        return [{"start": lo, "end": hi, "label": f"{lo:g}", "count": len(values)}]
    k = max(1, min(num_bins, len(values)))
    width = (hi - lo) / k
    counts = [0] * k
    for v in values:
        idx = int((v - lo) / width)
        if idx >= k:
            idx = k - 1
        counts[idx] += 1
    bins: list[dict[str, Any]] = []
    for i, c in enumerate(counts):
        b_start = lo + i * width
        b_end = lo + (i + 1) * width
        bins.append(
            {
                "start": round(b_start, 4),
                "end": round(b_end, 4),
                "label": f"{b_start:.1f}-{b_end:.1f}",
                "count": c,
            }
        )
    return bins


def _parse_tabular_rows(
    source: str,
    *,
    is_path: bool | None = None,
    sheet_name: str | None = None,
) -> tuple[list[str], list[list[Any]]]:
    treat_as_path = is_path
    if treat_as_path is None:
        treat_as_path = (
            "\n" not in source
            and "\r" not in source
            and len(source) < 4096
            and Path(source).is_file()
        )

    if treat_as_path:
        path = Path(source)
        if not path.is_file():
            raise FileNotFoundError(f"Data file not found: {path}")
        if path.suffix.lower() in (".xlsx", ".xlsm"):
            import openpyxl  # Lazy import per hot-standby RAM budget

            wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
            try:
                ws = wb[sheet_name] if sheet_name and sheet_name in wb.sheetnames else wb.active
                raw_rows = [list(r) for r in ws.iter_rows(values_only=True)]
            finally:
                wb.close()
            if not raw_rows:
                return [], []
            headers = [str(h if h is not None else f"col_{i+1}").strip() for i, h in enumerate(raw_rows[0])]
            return headers, raw_rows[1:]
        text = path.read_text(encoding="utf-8-sig")
    else:
        text = source

    if not text.strip():
        return [], []

    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel

    reader = csv.reader(io.StringIO(text), dialect=dialect)
    rows = [r for r in reader if any(str(c).strip() for c in r)]
    if not rows:
        return [], []
    headers = [str(h).strip() or f"col_{i+1}" for i, h in enumerate(rows[0])]
    return headers, rows[1:]


def csv_stats(
    source: str,
    *,
    is_path: bool | None = None,
    sheet_name: str | None = None,
) -> dict[str, Any]:
    """Compute descriptive stats + histogram bins for numeric columns in CSV/XLSX/text."""
    headers, data_rows = _parse_tabular_rows(source, is_path=is_path, sheet_name=sheet_name)
    if not headers:
        return {"row_count": 0, "columns": [], "numeric_columns": {}, "chart_series": []}

    numeric_columns: dict[str, dict[str, Any]] = {}
    chart_series: list[dict[str, Any]] = []

    for idx, col in enumerate(headers):
        non_empty = 0
        nums: list[float] = []
        for row in data_rows:
            cell = row[idx] if idx < len(row) else None
            if cell is None or str(cell).strip() == "":
                continue
            non_empty += 1
            fval = _to_float(cell)
            if fval is not None:
                nums.append(fval)

        if nums and (len(nums) >= max(1, non_empty * 0.5)):
            total = sum(nums)
            count = len(nums)
            avg = total / count
            med = statistics.median(nums)
            std = statistics.stdev(nums) if count >= 2 else 0.0
            bins = _build_histogram_bins(nums)
            stats_obj = {
                "count": count,
                "sum": round(total, 6),
                "avg": round(avg, 6),
                "min": round(min(nums), 6),
                "max": round(max(nums), 6),
                "median": round(float(med), 6),
                "stddev": round(float(std), 6),
                "bins": bins,
            }
            numeric_columns[col] = stats_obj
            chart_series.append({"column": col, "bins": bins})

    return {
        "row_count": len(data_rows),
        "columns": headers,
        "numeric_columns": numeric_columns,
        "chart_series": chart_series,
    }


def text_stats(text: str) -> dict[str, Any]:
    """Compute words, chars, lines, sentences, reading time (200 wpm), and top-10 words."""
    raw = text or ""
    tokens = re.findall(r"[A-Za-z0-9_']+", raw.lower())
    word_count = len(tokens)
    line_count = len(raw.splitlines()) if raw else 0
    sentence_parts = [s.strip() for s in re.split(r"[.!?]+", raw) if s.strip()]
    sentence_count = len(sentence_parts) if raw.strip() else 0
    reading_time_min = round(word_count / 200.0, 2)
    reading_time_s = int(round((word_count / 200.0) * 60.0))
    top_words = [{"word": w, "count": c} for w, c in Counter(tokens).most_common(10)]

    return {
        "words": word_count,
        "chars": len(raw),
        "chars_no_spaces": len(re.sub(r"\s+", "", raw)),
        "lines": line_count,
        "sentences": sentence_count,
        "reading_time_min": reading_time_min,
        "reading_time_s": reading_time_s,
        "top_words": top_words,
    }


def json_format(text: str, *, indent: int = 2) -> dict[str, Any]:
    """Validate and pretty-print JSON or report exact line/column syntax errors."""
    raw = text or ""
    try:
        parsed = json.loads(raw)
        formatted = json.dumps(parsed, indent=max(0, min(8, int(indent))), ensure_ascii=False)
        return {
            "valid": True,
            "formatted": formatted,
            "type": type(parsed).__name__,
            "length": len(parsed) if isinstance(parsed, (dict, list, str)) else 1,
        }
    except json.JSONDecodeError as exc:
        return {
            "valid": False,
            "error": exc.msg,
            "line": exc.lineno,
            "column": exc.colno,
            "pos": exc.pos,
        }


def text_diff(
    a: str,
    b: str,
    *,
    label_a: str = "a",
    label_b: str = "b",
) -> dict[str, Any]:
    """Compute unified line diff and added/removed/unchanged line counts."""
    lines_a = (a or "").splitlines(keepends=False)
    lines_b = (b or "").splitlines(keepends=False)
    diff_lines = list(
        difflib.unified_diff(lines_a, lines_b, fromfile=label_a, tofile=label_b, lineterm="")
    )
    added = 0
    removed = 0
    unchanged = 0
    matcher = difflib.SequenceMatcher(None, lines_a, lines_b)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            unchanged += i2 - i1
        elif tag == "insert":
            added += j2 - j1
        elif tag == "delete":
            removed += i2 - i1
        elif tag == "replace":
            removed += i2 - i1
            added += j2 - j1

    return {
        "identical": a == b,
        "added": added,
        "removed": removed,
        "unchanged": unchanged,
        "diff_lines": diff_lines,
        "unified": "\n".join(diff_lines),
    }


def file_hash(path: str | Path, *, algos: list[str] | None = None) -> dict[str, Any]:
    """Compute streaming cryptographic hashes (default SHA-256 and MD5) and file size."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"File not found: {p}")

    chosen = [a.lower().strip() for a in (algos or ["sha256", "md5"])]
    supported = {"sha256", "md5", "sha1", "sha512"}
    hashers: dict[str, Any] = {}
    for algo in chosen:
        if algo not in supported:
            raise ValueError(f"Unsupported hash algorithm '{algo}'")
        hashers[algo] = hashlib.new(algo)

    with p.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            for h in hashers.values():
                h.update(chunk)

    return {
        "path": str(p),
        "size_bytes": p.stat().st_size,
        "hashes": {algo: h.hexdigest() for algo, h in hashers.items()},
    }
