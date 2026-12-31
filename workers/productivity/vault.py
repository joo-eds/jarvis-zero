"""Dual Vault + user-folder file indexer, FTS5 search, Everything CLI hook, and trash Undo."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso

_SUBDIR_CATEGORY = {
    "notes": "note",
    "screenshots": "screenshot",
    "docs": "doc",
    "clips": "clip",
    "exports": "export",
}


def _sanitize_fts_query(query: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_.-]+", query or "")
    if not tokens:
        return ""
    return " ".join(f'"{t}"' for t in tokens)


def _infer_category(path: Path, vault_dir: Path) -> str:
    try:
        rel = path.resolve().relative_to(vault_dir.resolve())
        if rel.parts:
            top = rel.parts[0].lower()
            if top in _SUBDIR_CATEGORY:
                return _SUBDIR_CATEGORY[top]
    except ValueError:
        pass
    ext = path.suffix.lower()
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"):
        return "image"
    if ext in (".md", ".txt"):
        return "note"
    if ext in (".docx", ".pdf", ".xlsx", ".csv"):
        return "doc"
    return "user_file"


def _row_to_dict(row: Any, vault_dir: Path) -> dict[str, Any]:
    fpath = Path(row["file_path"])
    try:
        in_vault = fpath.resolve().is_relative_to(vault_dir.resolve())
    except Exception:
        in_vault = False
    return {
        "id": int(row["id"]),
        "title": row["title"],
        "file_path": row["file_path"],
        "category": row["category"],
        "size_bytes": int(row["size_bytes"]),
        "pinned": bool(row["pinned"]),
        "indexed_at": row["indexed_at"],
        "read_only": not in_vault,
    }


def find_everything_cli() -> str | None:
    """Locate Voidtools Everything CLI (es.exe) across PATH and common Windows folders."""
    es_bin = shutil.which("es.exe") or shutil.which("es")
    if es_bin:
        return es_bin
    candidates: list[Path] = [
        Path(r"C:\Program Files\Everything\es.exe"),
        Path(r"C:\Program Files (x86)\Everything\es.exe"),
    ]
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "JarvisZero" / "bin" / "es.exe")
        candidates.append(Path(local_app) / "Programs" / "Everything" / "es.exe")
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


def everything_status() -> dict[str, Any]:
    path = find_everything_cli()
    return {
        "installed": path is not None,
        "path": path,
        "engine": "everything_cli" if path else "fts5_local",
    }


def search_everything_cli(query: str, limit: int = 15, sort_recent: bool = True) -> list[dict[str, Any]]:
    """Voidtools Everything CLI (es.exe) adapter with date-modified sorting; returns [] cleanly if absent."""
    es_bin = find_everything_cli()
    if not es_bin or not query.strip():
        return []
    try:
        cmd = [es_bin, "-n", str(int(limit))]
        if sort_recent:
            cmd.extend(["-sort", "date-modified-descending"])
        cmd.append(query.strip())
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=3.0,
            shell=False,
        )
        if proc.returncode != 0:
            return []
        results: list[dict[str, Any]] = []
        for raw_line in proc.stdout.splitlines():
            p_str = raw_line.strip()
            if not p_str:
                continue
            p = Path(p_str)
            size = p.stat().st_size if p.exists() and p.is_file() else 0
            results.append(
                {
                    "id": None,
                    "title": p.stem or p.name,
                    "file_path": str(p),
                    "category": "everything",
                    "size_bytes": size,
                    "pinned": False,
                    "indexed_at": utc_now_iso(),
                    "read_only": True,
                }
            )
        return results
    except Exception:
        return []


def _fast_user_dirs_scan(user_dirs: list[Path], query: str, limit: int = 12, max_entries: int = 1500) -> list[dict[str, Any]]:
    """Bounded depth-2 filename scan fallback when es.exe is not installed."""
    q_low = (query or "").strip().lower()
    if not q_low:
        return []
    terms = [t for t in q_low.split() if t]
    matches: list[dict[str, Any]] = []
    scanned = 0
    for root in user_dirs:
        if not root.is_dir():
            continue
        stack: list[tuple[Path, int]] = [(root, 0)]
        while stack and len(matches) < limit and scanned < max_entries:
            cur, depth = stack.pop()
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        scanned += 1
                        if scanned >= max_entries:
                            break
                        name = entry.name
                        if name.startswith(".") or name in ("node_modules", "__pycache__", ".git", ".venv"):
                            continue
                        nl = name.lower()
                        if all(t in nl for t in terms):
                            try:
                                size = entry.stat().st_size if entry.is_file() else 0
                            except OSError:
                                size = 0
                            p = Path(entry.path)
                            matches.append(
                                {
                                    "id": None,
                                    "title": p.stem or p.name,
                                    "file_path": str(p),
                                    "category": "folder" if entry.is_dir() else "user_file",
                                    "size_bytes": size,
                                    "pinned": False,
                                    "indexed_at": utc_now_iso(),
                                    "read_only": True,
                                }
                            )
                            if len(matches) >= limit:
                                break
                        if depth < 2 and entry.is_dir(follow_symlinks=False):
                            stack.append((Path(entry.path), depth + 1))
            except OSError:
                continue
    return matches


class VaultManager:
    def __init__(
        self,
        db_path: Path,
        vault_dir: Path,
        user_dirs: list[Path] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.vault_dir = Path(vault_dir)
        self.trash_dir = self.vault_dir / "trash"
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        if user_dirs is not None:
            self.user_dirs = [Path(p) for p in user_dirs]
        else:
            home = Path.home()
            self.user_dirs = [home / "Downloads", home / "Documents", home / "Desktop"]
        init_jarvis_db(self.db_path)

    def _connect(self):
        return connect_jarvis_db(self.db_path)

    def _scan_dir_files(self, root: Path, skip_trash: bool = False, max_files: int = 2000) -> list[Path]:
        if not root.exists() or not root.is_dir():
            return []
        found: list[Path] = []
        trash_resolved = self.trash_dir.resolve()
        for dirpath, dirnames, filenames in os.walk(root):
            cur_dir = Path(dirpath)
            if skip_trash and cur_dir.resolve() == trash_resolved:
                dirnames[:] = []
                continue
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and (not skip_trash or d.lower() != "trash")]
            for fname in filenames:
                if fname.startswith("."):
                    continue
                fpath = cur_dir / fname
                if fpath.is_file():
                    found.append(fpath)
                    if len(found) >= max_files:
                        return found
        return found

    def index_vault(
        self,
        include_user_dirs: bool = False,
        extra_roots: list[Path | str] | None = None,
        max_files_per_root: int = 2000,
    ) -> dict[str, Any]:
        files: list[Path] = []
        files.extend(self._scan_dir_files(self.vault_dir, skip_trash=True, max_files=max_files_per_root))

        if include_user_dirs:
            for udir in self.user_dirs:
                files.extend(self._scan_dir_files(udir, skip_trash=False, max_files=max_files_per_root))

        if extra_roots:
            for eroot in extra_roots:
                files.extend(self._scan_dir_files(Path(eroot), skip_trash=False, max_files=max_files_per_root))

        now_iso = utc_now_iso()
        conn = self._connect()
        indexed_count = 0
        try:
            for fpath in files:
                try:
                    stat = fpath.stat()
                except OSError:
                    continue
                title = fpath.stem or fpath.name
                category = _infer_category(fpath, self.vault_dir)
                conn.execute(
                    """
                    INSERT INTO file_index (title, file_path, category, size_bytes, indexed_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(file_path) DO UPDATE SET
                        title = excluded.title,
                        category = excluded.category,
                        size_bytes = excluded.size_bytes,
                        indexed_at = excluded.indexed_at
                    """,
                    (title, str(fpath), category, int(stat.st_size), now_iso),
                )
                indexed_count += 1
            conn.commit()
        finally:
            conn.close()

        return {"indexed": indexed_count, "vault_dir": str(self.vault_dir)}

    def search(
        self,
        query: str,
        category: str | None = None,
        limit: int = 30,
        include_everything: bool = False,
    ) -> list[dict[str, Any]]:
        fts_query = _sanitize_fts_query(query)
        conn = self._connect()
        results: list[dict[str, Any]] = []
        try:
            if not fts_query:
                return self.list_files(category=category, limit=limit)

            if category:
                rows = conn.execute(
                    """
                    SELECT fi.*
                    FROM file_fts f
                    JOIN file_index fi ON fi.id = f.rowid
                    WHERE file_fts MATCH ? AND fi.category = ?
                    ORDER BY fi.pinned DESC, bm25(file_fts), fi.indexed_at DESC
                    LIMIT ?
                    """,
                    (fts_query, category, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT fi.*
                    FROM file_fts f
                    JOIN file_index fi ON fi.id = f.rowid
                    WHERE file_fts MATCH ?
                    ORDER BY fi.pinned DESC, bm25(file_fts), fi.indexed_at DESC
                    LIMIT ?
                    """,
                    (fts_query, int(limit)),
                ).fetchall()

            if not rows:
                like_pattern = f"%{query.strip()}%"
                if category:
                    rows = conn.execute(
                        """
                        SELECT * FROM file_index
                        WHERE (title LIKE ? OR file_path LIKE ?) AND category = ?
                        ORDER BY pinned DESC, indexed_at DESC LIMIT ?
                        """,
                        (like_pattern, like_pattern, category, int(limit)),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT * FROM file_index
                        WHERE title LIKE ? OR file_path LIKE ?
                        ORDER BY pinned DESC, indexed_at DESC LIMIT ?
                        """,
                        (like_pattern, like_pattern, int(limit)),
                    ).fetchall()

            results = [_row_to_dict(r, self.vault_dir) for r in rows]
        finally:
            conn.close()

        if include_everything and len(results) < limit:
            seen_paths = {r["file_path"] for r in results}
            remaining = limit - len(results)
            es_hits = search_everything_cli(query, limit=remaining)
            if not es_hits:
                es_hits = _fast_user_dirs_scan(self.user_dirs, query, limit=remaining)
            for es_item in es_hits:
                if es_item["file_path"] not in seen_paths:
                    results.append(es_item)
                    seen_paths.add(es_item["file_path"])
        return results

    def list_files(self, category: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            if category:
                rows = conn.execute(
                    "SELECT * FROM file_index WHERE category = ? ORDER BY pinned DESC, indexed_at DESC, id DESC LIMIT ?",
                    (category, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM file_index ORDER BY pinned DESC, indexed_at DESC, id DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [_row_to_dict(r, self.vault_dir) for r in rows]
        finally:
            conn.close()

    def _find_index_row(self, conn: Any, identifier: int | str) -> Any:
        if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.isdigit()):
            row = conn.execute("SELECT * FROM file_index WHERE id = ?", (int(identifier),)).fetchone()
            if row is not None:
                return row
        ident_str = str(identifier).strip()
        row = conn.execute("SELECT * FROM file_index WHERE file_path = ?", (ident_str,)).fetchone()
        if row is not None:
            return row
        return conn.execute(
            "SELECT * FROM file_index WHERE lower(title) = lower(?) ORDER BY id DESC LIMIT 1",
            (ident_str,),
        ).fetchone()

    def soft_delete(self, identifier: int | str) -> dict[str, Any]:
        conn = self._connect()
        try:
            row = self._find_index_row(conn, identifier)
            if row is None:
                target_path = Path(str(identifier))
                if not target_path.exists():
                    raise KeyError(f"Vault entry '{identifier}' not found")
                snapshot = {
                    "id": None,
                    "title": target_path.stem or target_path.name,
                    "file_path": str(target_path),
                    "category": _infer_category(target_path, self.vault_dir),
                    "size_bytes": target_path.stat().st_size,
                    "pinned": False,
                    "indexed_at": utc_now_iso(),
                }
            else:
                snapshot = _row_to_dict(row, self.vault_dir)

            src_path = Path(snapshot["file_path"])
            vault_resolved = self.vault_dir.resolve()
            if not src_path.resolve().is_relative_to(vault_resolved):
                raise PermissionError(f"Refusing to delete read-only file outside Vault: {src_path}")

            trash_path: Path | None = None
            if src_path.exists():
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                trash_path = self.trash_dir / f"{stamp}_{src_path.name}"
                counter = 2
                while trash_path.exists():
                    trash_path = self.trash_dir / f"{stamp}_{counter}_{src_path.name}"
                    counter += 1
                shutil.move(str(src_path), str(trash_path))

            conn.execute("DELETE FROM file_index WHERE file_path = ?", (snapshot["file_path"],))
            conn.execute("DELETE FROM notes WHERE file_path = ?", (snapshot["file_path"],))
            conn.commit()

            return {
                "deleted": True,
                "file_path": snapshot["file_path"],
                "trash_path": str(trash_path) if trash_path else None,
                "undo_state": {
                    "worker": "productivity",
                    "method": "vault.restore",
                    "params": {
                        "snapshot": snapshot,
                        "trash_path": str(trash_path) if trash_path else None,
                    },
                },
            }
        finally:
            conn.close()

    def toggle_pin(self, item_id: int, pinned: bool | None = None) -> dict[str, Any]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM file_index WHERE id = ?", (int(item_id),)).fetchone()
            if row is None:
                raise ValueError(f"Vault item {item_id} not found")
            prev_pinned = bool(row["pinned"])
            next_pinned = (not prev_pinned) if pinned is None else bool(pinned)
            conn.execute(
                "UPDATE file_index SET pinned = ? WHERE id = ?",
                (1 if next_pinned else 0, int(item_id)),
            )
            conn.commit()
            return {"id": int(item_id), "pinned": next_pinned}
        finally:
            conn.close()

    def restore_file(self, snapshot: dict[str, Any], trash_path: str | None = None) -> dict[str, Any]:
        raw_orig = snapshot.get("file_path")
        if not raw_orig:
            raise ValueError("snapshot.file_path is required")

        vault_resolved = self.vault_dir.resolve(strict=False)
        trash_resolved = self.trash_dir.resolve(strict=False)
        orig_resolved = Path(str(raw_orig)).resolve(strict=False)

        if not orig_resolved.is_relative_to(vault_resolved) or orig_resolved == vault_resolved:
            raise ValueError(f"Refusing to restore outside Vault: {raw_orig}")

        if trash_path is not None:
            trash_candidate = Path(str(trash_path)).resolve(strict=False)
            if not trash_candidate.is_relative_to(trash_resolved) or trash_candidate == trash_resolved:
                raise ValueError(f"Refusing to restore from outside Vault/trash: {trash_path}")
            orig_resolved.parent.mkdir(parents=True, exist_ok=True)
            if trash_candidate.exists():
                shutil.move(str(trash_candidate), str(orig_resolved))
        else:
            orig_resolved.parent.mkdir(parents=True, exist_ok=True)

        size_bytes = orig_resolved.stat().st_size if orig_resolved.exists() else int(snapshot.get("size_bytes", 0))
        now_iso = utc_now_iso()

        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO file_index (title, file_path, category, size_bytes, pinned, indexed_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(file_path) DO UPDATE SET
                    title = excluded.title,
                    category = excluded.category,
                    size_bytes = excluded.size_bytes,
                    indexed_at = excluded.indexed_at
                """,
                (
                    snapshot["title"],
                    str(orig_resolved),
                    snapshot.get("category", "user_file"),
                    size_bytes,
                    1 if snapshot.get("pinned") else 0,
                    now_iso,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM file_index WHERE file_path = ?", (str(orig_resolved),)).fetchone()
            return _row_to_dict(row, self.vault_dir)
        finally:
            conn.close()
