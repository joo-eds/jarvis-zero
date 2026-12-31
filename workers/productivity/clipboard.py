"""Real-time clipboard watcher with 500-item unpinned-first eviction, FTS5 search, and secret filter."""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path
from typing import Any

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso

PASSWORD_MANAGER_KEYWORDS = (
    "1password",
    "bitwarden",
    "keepass",
    "lastpass",
    "dashlane",
)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("openai_or_sk_key", re.compile(r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{20,}\b")),
    ("stripe_key", re.compile(r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b")),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]{12,}=*")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")),
    (
        "credential_assignment",
        re.compile(
            r"""(?i)["']?\b(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token|refresh[_-]?token|auth[_-]?token|client[_-]?secret|token)\b["']?\s*[:=]\s*["']?[^\s"',;}{]{6,}["']?"""
        ),
    ),
)


def detect_sensitive_clipboard(text: str, source_window: str = "") -> tuple[bool, str | None]:
    """Return (is_sensitive, reason) for secret content or password manager windows."""
    win_lower = (source_window or "").lower()
    for pm in PASSWORD_MANAGER_KEYWORDS:
        if pm in win_lower:
            return True, f"password_manager_window:{pm}"

    for name, pattern in _SECRET_PATTERNS:
        if pattern.search(text or ""):
            return True, f"secret_pattern:{name}"

    return False, None


def _infer_item_type(text: str, explicit_type: str | None = None, file_path: str | None = None) -> str:
    if explicit_type:
        return explicit_type
    if file_path:
        return "file"
    stripped = (text or "").strip()
    if stripped.startswith(("http://", "https://")):
        return "url"
    if re.match(r"^[A-Za-z]:\\.+", stripped) or stripped.startswith("/"):
        return "path"
    return "text"


def _sanitize_fts_query(query: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_.:/-]+", query or "")
    if not tokens:
        return ""
    return " ".join(f'"{t}"' for t in tokens)


def _row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "item_type": row["item_type"],
        "content_text": row["content_text"],
        "file_path": row["file_path"],
        "content_hash": row["content_hash"],
        "pinned": bool(row["pinned"]),
        "created_at": row["created_at"],
    }


class ClipboardManager:
    def __init__(self, db_path: Path, max_items: int = 500) -> None:
        self.db_path = Path(db_path)
        self.max_items = max(1, int(max_items))
        self._last_seq_num: int | None = None
        init_jarvis_db(self.db_path)

    def _connect(self):
        return connect_jarvis_db(self.db_path)

    def _evict_if_needed(self, conn: Any) -> int:
        total = int(conn.execute("SELECT COUNT(*) FROM clipboard_items").fetchone()[0])
        excess = total - self.max_items
        if excess <= 0:
            return 0
        rows = conn.execute(
            """
            SELECT id FROM clipboard_items
            WHERE pinned = 0
            ORDER BY created_at ASC, id ASC
            LIMIT ?
            """,
            (excess,),
        ).fetchall()
        if not rows:
            return 0
        ids = [(r["id"],) for r in rows]
        conn.executemany("DELETE FROM clipboard_items WHERE id = ?", ids)
        return len(ids)

    def inject(
        self,
        text: str,
        item_type: str | None = None,
        file_path: str | None = None,
        source_window: str = "",
    ) -> dict[str, Any]:
        content = str(text or "")
        if not content.strip() and not file_path:
            return {"stored": False, "skipped": True, "reason": "empty"}

        is_secret, reason = detect_sensitive_clipboard(content, source_window=source_window)
        if is_secret:
            return {"stored": False, "skipped": True, "reason": reason}

        resolved_type = _infer_item_type(content, explicit_type=item_type, file_path=file_path)
        hash_input = f"{resolved_type}:{file_path or ''}:{content}".encode("utf-8", errors="replace")
        content_hash = hashlib.sha256(hash_input).hexdigest()
        now_iso = utc_now_iso()

        conn = self._connect()
        try:
            existing = conn.execute(
                "SELECT * FROM clipboard_items WHERE content_hash = ?",
                (content_hash,),
            ).fetchone()
            if existing is not None:
                conn.execute(
                    "UPDATE clipboard_items SET created_at = ? WHERE id = ?",
                    (now_iso, existing["id"]),
                )
                conn.commit()
                refreshed = conn.execute(
                    "SELECT * FROM clipboard_items WHERE id = ?",
                    (existing["id"],),
                ).fetchone()
                item = _row_to_dict(refreshed)
                item["stored"] = True
                item["deduplicated"] = True
                item["evicted"] = 0
                return item

            cur = conn.execute(
                """
                INSERT INTO clipboard_items (item_type, content_text, file_path, content_hash, pinned, created_at)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (resolved_type, content, file_path, content_hash, now_iso),
            )
            evicted = self._evict_if_needed(conn)
            conn.commit()
            row = conn.execute("SELECT * FROM clipboard_items WHERE id = ?", (cur.lastrowid,)).fetchone()
            item = _row_to_dict(row)
            item["stored"] = True
            item["deduplicated"] = False
            item["evicted"] = evicted
            return item
        finally:
            conn.close()

    def poll_once(self) -> dict[str, Any] | None:
        """Poll Windows clipboard once if running on win32; no-op on non-win32 or empty."""
        if sys.platform != "win32":
            return None
        try:
            import win32clipboard  # type: ignore[import-untyped]
            import win32con  # type: ignore[import-untyped]
            import win32gui  # type: ignore[import-untyped]
        except ImportError:
            return None

        try:
            seq = win32clipboard.GetClipboardSequenceNumber()
            if self._last_seq_num is not None and seq == self._last_seq_num:
                return None
            self._last_seq_num = seq

            source_window = ""
            try:
                fg = win32gui.GetForegroundWindow()
                if fg:
                    source_window = win32gui.GetWindowText(fg) or ""
            except Exception:
                source_window = ""

            win32clipboard.OpenClipboard()
            try:
                if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                    data = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                    if isinstance(data, str) and data.strip():
                        return self.inject(data, source_window=source_window)
                elif win32clipboard.IsClipboardFormatAvailable(win32con.CF_HDROP):
                    files = win32clipboard.GetClipboardData(win32con.CF_HDROP)
                    if files:
                        joined = "\n".join(str(p) for p in files)
                        return self.inject(
                            joined,
                            item_type="file",
                            file_path=str(files[0]),
                            source_window=source_window,
                        )
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            return None
        return None

    def pin(self, item_id: int, pinned: bool | None = None) -> dict[str, Any]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM clipboard_items WHERE id = ?", (int(item_id),)).fetchone()
            if row is None:
                raise KeyError(f"Clipboard item {item_id} not found")
            prev_pinned = bool(row["pinned"])
            new_pinned = (not prev_pinned) if pinned is None else bool(pinned)
            conn.execute(
                "UPDATE clipboard_items SET pinned = ? WHERE id = ?",
                (1 if new_pinned else 0, int(item_id)),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM clipboard_items WHERE id = ?", (int(item_id),)).fetchone()
            item = _row_to_dict(updated)
            item["undo_state"] = {
                "worker": "productivity",
                "method": "clipboard.pin",
                "params": {"id": item["id"], "pinned": prev_pinned},
            }
            return item
        finally:
            conn.close()

    def search(self, query: str, limit: int = 30) -> list[dict[str, Any]]:
        fts_query = _sanitize_fts_query(query)
        conn = self._connect()
        try:
            if not fts_query:
                return self.list_items(limit=limit)
            rows = conn.execute(
                """
                SELECT c.*
                FROM clip_fts f
                JOIN clipboard_items c ON c.id = f.rowid
                WHERE clip_fts MATCH ?
                ORDER BY c.pinned DESC, c.created_at DESC, c.id DESC
                LIMIT ?
                """,
                (fts_query, int(limit)),
            ).fetchall()
            if not rows:
                like_pattern = f"%{query.strip()}%"
                rows = conn.execute(
                    """
                    SELECT * FROM clipboard_items
                    WHERE content_text LIKE ?
                    ORDER BY pinned DESC, created_at DESC, id DESC
                    LIMIT ?
                    """,
                    (like_pattern, int(limit)),
                ).fetchall()
            return [_row_to_dict(r) for r in rows]
        finally:
            conn.close()

    def list_items(self, limit: int = 50, pinned_only: bool = False) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            if pinned_only:
                rows = conn.execute(
                    "SELECT * FROM clipboard_items WHERE pinned = 1 ORDER BY created_at DESC, id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM clipboard_items ORDER BY pinned DESC, created_at DESC, id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [_row_to_dict(r) for r in rows]
        finally:
            conn.close()

    def delete(self, item_id: int) -> dict[str, Any]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM clipboard_items WHERE id = ?", (int(item_id),)).fetchone()
            if row is None:
                raise KeyError(f"Clipboard item {item_id} not found")
            conn.execute("DELETE FROM clipboard_items WHERE id = ?", (int(item_id),))
            conn.commit()
            return {"deleted": True, "id": int(item_id)}
        finally:
            conn.close()
