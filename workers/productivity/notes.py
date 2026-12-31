"""Markdown notes manager backed by Vault/notes/*.md and SQLite FTS5."""

from __future__ import annotations

import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso

_TAG_RE = re.compile(r"(?:^|\s)#([A-Za-z0-9_-]{1,48})")
_SLUG_RE = re.compile(r"[^a-z0-9]+")


def extract_tags(text: str, extra_tags: list[str] | None = None) -> list[str]:
    found = [m.group(1).lower() for m in _TAG_RE.finditer(text or "")]
    if extra_tags:
        for t in extra_tags:
            clean = str(t).strip().lstrip("#").lower()
            if clean:
                found.append(clean)
    deduped: list[str] = []
    seen: set[str] = set()
    for tag in found:
        if tag not in seen:
            seen.add(tag)
            deduped.append(tag)
    return deduped


def derive_auto_title(content: str, explicit_title: str | None = None) -> str:
    if explicit_title and explicit_title.strip():
        return explicit_title.strip()
    for line in (content or "").splitlines():
        stripped = line.strip().lstrip("#").strip()
        if stripped:
            words = stripped.split()
            title = " ".join(words[:7])
            return title[:80] if len(title) > 80 else title
    return f"Catatan {datetime.now(timezone.utc).strftime('%H%M%S')}"


def _slugify(title: str) -> str:
    slug = _SLUG_RE.sub("-", title.lower()).strip("-")
    return (slug[:48] or "note").strip("-")


def _sanitize_fts_query(query: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_#-]+", query or "")
    cleaned = [t.lstrip("#") for t in tokens if t.lstrip("#")]
    if not cleaned:
        return ""
    return " ".join(f'"{t}"' for t in cleaned)


def _format_markdown(title: str, created_at: str, updated_at: str, tags: list[str], body: str) -> str:
    tag_str = ", ".join(tags)
    safe_title = title.replace('"', '\\"')
    return (
        "---\n"
        f'title: "{safe_title}"\n'
        f"created_at: {created_at}\n"
        f"updated_at: {updated_at}\n"
        f"tags: [{tag_str}]\n"
        "---\n\n"
        f"{body.rstrip()}\n"
    )


def _strip_frontmatter(raw: str) -> str:
    if raw.startswith("---\n"):
        end_idx = raw.find("\n---\n", 4)
        if end_idx != -1:
            return raw[end_idx + 5 :].lstrip("\n")
    return raw


def _row_to_dict(row: Any) -> dict[str, Any]:
    tags_list = [t for t in str(row["tags"] or "").split() if t]
    return {
        "id": int(row["id"]),
        "title": row["title"],
        "file_path": row["file_path"],
        "tags": tags_list,
        "tags_text": row["tags"],
        "content_preview": row["content_preview"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


class NotesManager:
    def __init__(self, db_path: Path, vault_dir: Path) -> None:
        self.db_path = Path(db_path)
        self.vault_dir = Path(vault_dir)
        self.notes_dir = self.vault_dir / "notes"
        self.trash_dir = self.vault_dir / "trash"
        self.notes_dir.mkdir(parents=True, exist_ok=True)
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        init_jarvis_db(self.db_path)

    def _connect(self):
        return connect_jarvis_db(self.db_path)

    def _unique_note_path(self, title: str) -> Path:
        date_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        slug = _slugify(title)
        candidate = self.notes_dir / f"{date_prefix}_{slug}.md"
        counter = 2
        while candidate.exists():
            candidate = self.notes_dir / f"{date_prefix}_{slug}-{counter}.md"
            counter += 1
        return candidate

    def create(
        self,
        content: str,
        title: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        body = (content or "").strip()
        if not body:
            raise ValueError("Note content cannot be empty")
        resolved_title = derive_auto_title(body, title)
        extracted_tags = extract_tags(f"{resolved_title}\n{body}", tags)
        now_iso = utc_now_iso()
        note_path = self._unique_note_path(resolved_title)

        md_text = _format_markdown(resolved_title, now_iso, now_iso, extracted_tags, body)
        note_path.write_text(md_text, encoding="utf-8")

        tags_text = " ".join(extracted_tags)
        preview = body[:400]
        size_bytes = note_path.stat().st_size

        conn = self._connect()
        try:
            cur = conn.execute(
                """
                INSERT INTO notes (title, file_path, tags, content_preview, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (resolved_title, str(note_path), tags_text, preview, now_iso, now_iso),
            )
            conn.execute(
                """
                INSERT INTO file_index (title, file_path, category, size_bytes, indexed_at)
                VALUES (?, ?, 'note', ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    title = excluded.title,
                    category = excluded.category,
                    size_bytes = excluded.size_bytes,
                    indexed_at = excluded.indexed_at
                """,
                (resolved_title, str(note_path), size_bytes, now_iso),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM notes WHERE id = ?", (cur.lastrowid,)).fetchone()
            item = _row_to_dict(row)
            item["content"] = body
            item["size_bytes"] = size_bytes
            item["undo_state"] = {
                "worker": "productivity",
                "method": "note.delete",
                "params": {"id": item["id"]},
            }
            return item
        finally:
            conn.close()

    def _find_row(self, conn: Any, identifier: int | str) -> Any:
        if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.isdigit()):
            row = conn.execute("SELECT * FROM notes WHERE id = ?", (int(identifier),)).fetchone()
            if row is not None:
                return row
        ident_str = str(identifier).strip()
        row = conn.execute("SELECT * FROM notes WHERE file_path = ?", (ident_str,)).fetchone()
        if row is not None:
            return row
        row = conn.execute(
            "SELECT * FROM notes WHERE lower(title) = lower(?) ORDER BY id DESC LIMIT 1",
            (ident_str,),
        ).fetchone()
        if row is not None:
            return row
        row = conn.execute(
            "SELECT * FROM notes WHERE lower(title) LIKE lower(?) ORDER BY id DESC LIMIT 1",
            (f"%{ident_str}%",),
        ).fetchone()
        return row

    def get(self, identifier: int | str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = self._find_row(conn, identifier)
            if row is None:
                return None
            item = _row_to_dict(row)
            path = Path(row["file_path"])
            if path.exists():
                raw = path.read_text(encoding="utf-8")
                item["content"] = _strip_frontmatter(raw)
                item["size_bytes"] = path.stat().st_size
            else:
                item["content"] = row["content_preview"]
                item["size_bytes"] = 0
            return item
        finally:
            conn.close()

    def append_note(self, identifier: int | str, text: str) -> dict[str, Any]:
        addition = (text or "").strip()
        if not addition:
            raise ValueError("Append text cannot be empty")
        conn = self._connect()
        try:
            row = self._find_row(conn, identifier)
            if row is None:
                raise KeyError(f"Note '{identifier}' not found")
            note_path = Path(row["file_path"])
            if not note_path.exists():
                raise FileNotFoundError(f"Note file missing: {note_path}")

            prev_raw = note_path.read_text(encoding="utf-8")
            prev_body = _strip_frontmatter(prev_raw).rstrip()
            new_body = f"{prev_body}\n{addition}" if prev_body else addition

            prev_tags = [t for t in str(row["tags"] or "").split() if t]
            new_tags = extract_tags(f"{row['title']}\n{new_body}", prev_tags)
            now_iso = utc_now_iso()

            updated_raw = _format_markdown(row["title"], row["created_at"], now_iso, new_tags, new_body)
            note_path.write_text(updated_raw, encoding="utf-8")
            size_bytes = note_path.stat().st_size
            tags_text = " ".join(new_tags)
            preview = new_body[:400]

            conn.execute(
                """
                UPDATE notes
                SET tags = ?, content_preview = ?, updated_at = ?
                WHERE id = ?
                """,
                (tags_text, preview, now_iso, row["id"]),
            )
            conn.execute(
                """
                UPDATE file_index
                SET size_bytes = ?, indexed_at = ?
                WHERE file_path = ?
                """,
                (size_bytes, now_iso, str(note_path)),
            )
            conn.commit()
            updated_row = conn.execute("SELECT * FROM notes WHERE id = ?", (row["id"],)).fetchone()
            item = _row_to_dict(updated_row)
            item["content"] = new_body
            item["size_bytes"] = size_bytes
            item["undo_state"] = {
                "worker": "productivity",
                "method": "note.restore_content",
                "params": {
                    "id": item["id"],
                    "previous_raw": prev_raw,
                    "previous_tags": row["tags"],
                    "previous_preview": row["content_preview"],
                    "previous_updated_at": row["updated_at"],
                },
            }
            return item
        finally:
            conn.close()

    def restore_content(
        self,
        note_id: int,
        previous_raw: str,
        previous_tags: str,
        previous_preview: str,
        previous_updated_at: str,
    ) -> dict[str, Any]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM notes WHERE id = ?", (int(note_id),)).fetchone()
            if row is None:
                raise KeyError(f"Note {note_id} not found")
            note_path = Path(row["file_path"])
            note_path.write_text(previous_raw, encoding="utf-8")
            size_bytes = note_path.stat().st_size
            conn.execute(
                "UPDATE notes SET tags = ?, content_preview = ?, updated_at = ? WHERE id = ?",
                (previous_tags, previous_preview, previous_updated_at, int(note_id)),
            )
            conn.execute(
                "UPDATE file_index SET size_bytes = ?, indexed_at = ? WHERE file_path = ?",
                (size_bytes, utc_now_iso(), str(note_path)),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM notes WHERE id = ?", (int(note_id),)).fetchone()
            return _row_to_dict(updated)
        finally:
            conn.close()

    def search_notes(self, query: str, limit: int = 20) -> list[dict[str, Any]]:
        fts_query = _sanitize_fts_query(query)
        conn = self._connect()
        try:
            if not fts_query:
                rows = conn.execute(
                    "SELECT * FROM notes ORDER BY updated_at DESC, id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
                return [_row_to_dict(r) for r in rows]

            rows = conn.execute(
                """
                SELECT n.*
                FROM notes_fts f
                JOIN notes n ON n.id = f.rowid
                WHERE notes_fts MATCH ?
                ORDER BY bm25(notes_fts), n.updated_at DESC
                LIMIT ?
                """,
                (fts_query, int(limit)),
            ).fetchall()
            if not rows:
                like_pattern = f"%{query.strip()}%"
                rows = conn.execute(
                    """
                    SELECT * FROM notes
                    WHERE title LIKE ? OR tags LIKE ? OR content_preview LIKE ?
                    ORDER BY updated_at DESC LIMIT ?
                    """,
                    (like_pattern, like_pattern, like_pattern, int(limit)),
                ).fetchall()
            return [_row_to_dict(r) for r in rows]
        finally:
            conn.close()

    def list_notes(self, limit: int = 50) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM notes ORDER BY updated_at DESC, id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [_row_to_dict(r) for r in rows]
        finally:
            conn.close()

    def delete_note(self, identifier: int | str) -> dict[str, Any]:
        conn = self._connect()
        try:
            row = self._find_row(conn, identifier)
            if row is None:
                raise KeyError(f"Note '{identifier}' not found")
            snapshot = _row_to_dict(row)
            src_path = Path(row["file_path"])
            trash_path: Path | None = None
            if src_path.exists():
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                trash_path = self.trash_dir / f"{stamp}_{src_path.name}"
                counter = 2
                while trash_path.exists():
                    trash_path = self.trash_dir / f"{stamp}_{counter}_{src_path.name}"
                    counter += 1
                shutil.move(str(src_path), str(trash_path))

            conn.execute("DELETE FROM notes WHERE id = ?", (row["id"],))
            conn.execute("DELETE FROM file_index WHERE file_path = ?", (row["file_path"],))
            conn.commit()
            return {
                "deleted": True,
                "id": snapshot["id"],
                "file_path": snapshot["file_path"],
                "trash_path": str(trash_path) if trash_path else None,
                "undo_state": {
                    "worker": "productivity",
                    "method": "note.restore",
                    "params": {
                        "snapshot": snapshot,
                        "trash_path": str(trash_path) if trash_path else None,
                    },
                },
            }
        finally:
            conn.close()

    def restore_note(self, snapshot: dict[str, Any], trash_path: str | None = None) -> dict[str, Any]:
        raw_orig = snapshot.get("file_path")
        if not raw_orig:
            raise ValueError("snapshot.file_path is required")

        notes_resolved = self.notes_dir.resolve(strict=False)
        trash_resolved = self.trash_dir.resolve(strict=False)
        orig_resolved = Path(str(raw_orig)).resolve(strict=False)

        if not orig_resolved.is_relative_to(notes_resolved) or orig_resolved == notes_resolved:
            raise ValueError(f"Refusing to restore note outside Vault/notes: {raw_orig}")

        if trash_path is not None:
            trash_candidate = Path(str(trash_path)).resolve(strict=False)
            if not trash_candidate.is_relative_to(trash_resolved) or trash_candidate == trash_resolved:
                raise ValueError(f"Refusing to restore note from outside Vault/trash: {trash_path}")
            orig_resolved.parent.mkdir(parents=True, exist_ok=True)
            if trash_candidate.exists():
                shutil.move(str(trash_candidate), str(orig_resolved))
        else:
            orig_resolved.parent.mkdir(parents=True, exist_ok=True)

        size_bytes = orig_resolved.stat().st_size if orig_resolved.exists() else 0

        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO notes (id, title, file_path, tags, content_preview, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(snapshot["id"]),
                    snapshot["title"],
                    str(orig_resolved),
                    snapshot.get("tags_text", ""),
                    snapshot.get("content_preview", ""),
                    snapshot.get("created_at", utc_now_iso()),
                    snapshot.get("updated_at", utc_now_iso()),
                ),
            )
            conn.execute(
                """
                INSERT INTO file_index (title, file_path, category, size_bytes, indexed_at)
                VALUES (?, ?, 'note', ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    title = excluded.title,
                    size_bytes = excluded.size_bytes,
                    indexed_at = excluded.indexed_at
                """,
                (snapshot["title"], str(orig_resolved), size_bytes, utc_now_iso()),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM notes WHERE id = ?", (int(snapshot["id"]),)).fetchone()
            return _row_to_dict(row)
        finally:
            conn.close()
