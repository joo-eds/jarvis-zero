"""Word .docx generator with 4 structured templates (rapat, laporan, surat, tabel)."""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso

VALID_TEMPLATES = ("rapat", "laporan", "surat", "tabel")
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _slugify(text: str) -> str:
    slug = _SLUG_RE.sub("-", (text or "dokumen").lower()).strip("-")
    return (slug[:40] or "dokumen").strip("-")


def _add_table(doc: Any, headers: list[str], rows: list[list[Any]]) -> None:
    if not headers and not rows:
        return
    ncols = len(headers) if headers else max((len(r) for r in rows), default=1)
    total_rows = (1 if headers else 0) + len(rows)
    table = doc.add_table(rows=max(1, total_rows), cols=ncols)
    table.style = "Table Grid"
    row_offset = 0
    if headers:
        for col_idx, h in enumerate(headers):
            cell = table.cell(0, col_idx)
            cell.text = str(h)
            if cell.paragraphs and cell.paragraphs[0].runs:
                cell.paragraphs[0].runs[0].bold = True
        row_offset = 1
    for r_idx, row_vals in enumerate(rows):
        for c_idx in range(ncols):
            val = row_vals[c_idx] if c_idx < len(row_vals) else ""
            table.cell(row_offset + r_idx, c_idx).text = str(val)


def _render_rapat(doc: Any, title: str, data: dict[str, Any]) -> None:
    doc.add_heading(title, level=0)
    date_str = str(data.get("date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    doc.add_paragraph(f"Tanggal: {date_str}")

    attendees = data.get("attendees") or []
    if attendees:
        doc.add_heading("Peserta", level=1)
        for person in attendees:
            doc.add_paragraph(str(person), style="List Bullet")

    agenda = data.get("agenda") or []
    if agenda:
        doc.add_heading("Agenda", level=1)
        for idx, item in enumerate(agenda, start=1):
            doc.add_paragraph(f"{idx}. {item}")

    decisions = data.get("decisions") or []
    if decisions:
        doc.add_heading("Keputusan", level=1)
        for dec in decisions:
            doc.add_paragraph(str(dec), style="List Bullet")

    action_items = data.get("action_items") or []
    if action_items:
        doc.add_heading("Action Items", level=1)
        if isinstance(action_items[0], dict):
            headers = ["Task", "Owner", "Due"]
            rows = [
                [it.get("task", ""), it.get("owner", ""), it.get("due", "")]
                for it in action_items
            ]
            _add_table(doc, headers, rows)
        else:
            for item in action_items:
                doc.add_paragraph(str(item), style="List Bullet")


def _render_laporan(doc: Any, title: str, data: dict[str, Any]) -> None:
    doc.add_heading(title, level=0)
    author = data.get("author")
    date_str = str(data.get("date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    meta_line = f"Tanggal: {date_str}" + (f" | Penulis: {author}" if author else "")
    doc.add_paragraph(meta_line)

    summary = data.get("summary") or data.get("executive_summary") or ""
    if summary:
        doc.add_heading("Ringkasan Eksekutif", level=1)
        doc.add_paragraph(str(summary))

    sections = data.get("sections") or []
    for sec in sections:
        if isinstance(sec, dict):
            if sec.get("heading"):
                doc.add_heading(str(sec["heading"]), level=1)
            if sec.get("body"):
                doc.add_paragraph(str(sec["body"]))
        else:
            doc.add_paragraph(str(sec))

    metrics = data.get("metrics") or []
    if metrics:
        doc.add_heading("Metrik", level=1)
        if isinstance(metrics[0], dict):
            headers = list(metrics[0].keys())
            rows = [[m.get(h, "") for h in headers] for m in metrics]
            _add_table(doc, headers, rows)
        else:
            headers = data.get("metrics_headers") or ["Metrik", "Nilai"]
            _add_table(doc, headers, metrics)


def _render_surat(doc: Any, title: str, data: dict[str, Any]) -> None:
    sender = data.get("sender") or "JARVIS Zero Office"
    doc.add_paragraph(str(sender))
    date_str = str(data.get("date") or datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    doc.add_paragraph(f"Tanggal: {date_str}")

    recipient = data.get("recipient") or "Penerima"
    doc.add_paragraph(f"Kepada Yth: {recipient}")
    subject = data.get("subject") or title
    p_subj = doc.add_paragraph()
    run = p_subj.add_run(f"Perihal: {subject}")
    run.bold = True

    salutation = data.get("salutation") or "Dengan hormat,"
    doc.add_paragraph(str(salutation))

    body = data.get("body") or ""
    if isinstance(body, list):
        for para in body:
            doc.add_paragraph(str(para))
    else:
        for para in str(body).split("\n\n"):
            if para.strip():
                doc.add_paragraph(para.strip())

    signoff = data.get("sign_off") or "Hormat kami,"
    doc.add_paragraph(str(signoff))
    doc.add_paragraph(str(data.get("signature") or sender))


def _render_tabel(doc: Any, title: str, data: dict[str, Any]) -> None:
    doc.add_heading(title, level=0)
    headers: list[str] = [str(h) for h in (data.get("headers") or [])]
    rows: list[list[Any]] = list(data.get("rows") or [])

    if not rows and data.get("csv_text"):
        parsed = list(csv.reader(io.StringIO(str(data["csv_text"]).strip())))
        if parsed:
            if not headers:
                headers = parsed[0]
                rows = parsed[1:]
            else:
                rows = parsed

    if not rows and data.get("json_rows"):
        jrows = list(data["json_rows"])
        if jrows and isinstance(jrows[0], dict):
            if not headers:
                headers = list(jrows[0].keys())
            rows = [[item.get(h, "") for h in headers] for item in jrows]

    _add_table(doc, headers, rows)


class DocxGenerator:
    def __init__(self, db_path: Path, vault_dir: Path) -> None:
        self.db_path = Path(db_path)
        self.vault_dir = Path(vault_dir)
        self.docs_dir = self.vault_dir / "docs"
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        init_jarvis_db(self.db_path)

    def _connect(self):
        return connect_jarvis_db(self.db_path)

    def _unique_doc_path(self, title: str, filename: str | None = None) -> Path:
        if filename:
            clean = Path(filename).name
            if not clean.lower().endswith(".docx"):
                clean += ".docx"
            candidate = self.docs_dir / clean
        else:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            candidate = self.docs_dir / f"{stamp}_{_slugify(title)}.docx"
        counter = 2
        stem = candidate.stem
        while candidate.exists():
            candidate = self.docs_dir / f"{stem}_{counter}.docx"
            counter += 1
        return candidate

    def generate(
        self,
        template: str,
        title: str | None = None,
        data: dict[str, Any] | None = None,
        filename: str | None = None,
    ) -> dict[str, Any]:
        import docx  # type: ignore[import-untyped]

        tpl = (template or "").strip().lower()
        if tpl not in VALID_TEMPLATES:
            raise ValueError(f"Unsupported docx template '{template}'. Expected one of: {VALID_TEMPLATES}")

        payload = dict(data or {})
        resolved_title = (title or payload.get("title") or f"Dokumen {tpl.capitalize()}").strip()

        doc = docx.Document()
        if tpl == "rapat":
            _render_rapat(doc, resolved_title, payload)
        elif tpl == "laporan":
            _render_laporan(doc, resolved_title, payload)
        elif tpl == "surat":
            _render_surat(doc, resolved_title, payload)
        elif tpl == "tabel":
            _render_tabel(doc, resolved_title, payload)

        out_path = self._unique_doc_path(resolved_title, filename=filename)
        doc.save(str(out_path))
        size_bytes = out_path.stat().st_size
        now_iso = utc_now_iso()

        conn = self._connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO file_index (title, file_path, category, size_bytes, indexed_at)
                VALUES (?, ?, 'doc', ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    title = excluded.title,
                    category = excluded.category,
                    size_bytes = excluded.size_bytes,
                    indexed_at = excluded.indexed_at
                """,
                (resolved_title, str(out_path), size_bytes, now_iso),
            )
            conn.commit()
            row = conn.execute("SELECT id FROM file_index WHERE file_path = ?", (str(out_path),)).fetchone()
            file_id = int(row["id"]) if row is not None else int(cur.lastrowid or 0)
        finally:
            conn.close()

        return {
            "id": file_id,
            "title": resolved_title,
            "template": tpl,
            "file_path": str(out_path),
            "category": "doc",
            "size_bytes": int(size_bytes),
            "created_at": now_iso,
            "undo_state": {
                "worker": "productivity",
                "method": "vault.delete",
                "params": {"identifier": str(out_path)},
            },
        }
