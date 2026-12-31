"""Persistent SQLite Task / To-Do manager for JARVIS Zero v3.0."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso

_VALID_PRIORITIES = {"low", "normal", "high"}
_VALID_STATUSES = {"todo", "done"}


def _row_to_task(row: Any) -> dict[str, Any]:
    tags: list[str] = []
    raw_tags = row["tags_json"] if "tags_json" in row.keys() else "[]"
    try:
        parsed = json.loads(raw_tags or "[]")
        if isinstance(parsed, list):
            tags = [str(t) for t in parsed]
    except Exception:  # noqa: BLE001
        tags = []
    return {
        "id": int(row["id"]),
        "title": str(row["title"]),
        "notes": str(row["notes"] or ""),
        "priority": str(row["priority"] or "normal"),
        "status": str(row["status"] or "todo"),
        "due_at": row["due_at"],
        "tags": tags,
        "created_at": row["created_at"],
        "completed_at": row["completed_at"],
    }


class TaskManager:
    """Thread-safe SQLite CRUD task/to-do manager."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        init_jarvis_db(self.db_path)

    def create_task(
        self,
        title: str,
        *,
        notes: str = "",
        priority: str = "normal",
        due_at: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        clean = (title or "").strip()
        if not clean:
            raise ValueError("Judul tugas tidak boleh kosong.")
        prio = (priority or "normal").strip().lower()
        if prio not in _VALID_PRIORITIES:
            prio = "normal"
        tags_list = [str(t).strip() for t in (tags or []) if str(t).strip()]
        now = utc_now_iso()

        conn = connect_jarvis_db(self.db_path)
        try:
            cur = conn.execute(
                """
                INSERT INTO tasks (title, notes, priority, status, due_at, tags_json, created_at)
                VALUES (?, ?, ?, 'todo', ?, ?, ?)
                """,
                (clean, (notes or "").strip(), prio, due_at, json.dumps(tags_list), now),
            )
            tid = int(cur.lastrowid)
            conn.commit()
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
            task = _row_to_task(row)
            task["undo_state"] = {
                "worker": "productivity",
                "method": "task.delete",
                "params": {"id": tid},
            }
            return task
        finally:
            conn.close()

    def list_tasks(self, *, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        cap = max(1, min(200, int(limit)))
        conn = connect_jarvis_db(self.db_path)
        try:
            if status and status in _VALID_STATUSES:
                rows = conn.execute(
                    "SELECT * FROM tasks WHERE status = ? ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, id DESC LIMIT ?",
                    (status, cap),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tasks ORDER BY CASE status WHEN 'todo' THEN 0 ELSE 1 END, "
                    "CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, id DESC LIMIT ?",
                    (cap,),
                ).fetchall()
            return [_row_to_task(r) for r in rows]
        finally:
            conn.close()

    def _find_task_row(self, conn: Any, task_id: int | None = None, query: str | None = None) -> Any:
        if task_id is not None and int(task_id) > 0:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (int(task_id),)).fetchone()
            if row is not None:
                return row
        q = (query or "").strip()
        if q:
            if q.isdigit():
                row = conn.execute("SELECT * FROM tasks WHERE id = ?", (int(q),)).fetchone()
                if row is not None:
                    return row
            row = conn.execute(
                "SELECT * FROM tasks WHERE lower(title) LIKE ? ORDER BY CASE status WHEN 'todo' THEN 0 ELSE 1 END, id DESC LIMIT 1",
                (f"%{q.lower()}%",),
            ).fetchone()
            if row is not None:
                return row
        return None

    def complete_task(self, *, task_id: int | None = None, query: str | None = None) -> dict[str, Any]:
        conn = connect_jarvis_db(self.db_path)
        try:
            row = self._find_task_row(conn, task_id=task_id, query=query)
            if row is None:
                raise KeyError("Tugas tidak ditemukan.")
            tid = int(row["id"])
            now = utc_now_iso()
            conn.execute(
                "UPDATE tasks SET status = 'done', completed_at = ? WHERE id = ?",
                (now, tid),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
            return _row_to_task(updated)
        finally:
            conn.close()

    def toggle_task(self, task_id: int) -> dict[str, Any]:
        conn = connect_jarvis_db(self.db_path)
        try:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (int(task_id),)).fetchone()
            if row is None:
                raise KeyError(f"Tugas #{task_id} tidak ditemukan.")
            next_status = "todo" if row["status"] == "done" else "done"
            completed_at = utc_now_iso() if next_status == "done" else None
            conn.execute(
                "UPDATE tasks SET status = ?, completed_at = ? WHERE id = ?",
                (next_status, completed_at, int(task_id)),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM tasks WHERE id = ?", (int(task_id),)).fetchone()
            return _row_to_task(updated)
        finally:
            conn.close()

    def delete_task(self, *, task_id: int | None = None, query: str | None = None) -> dict[str, Any]:
        conn = connect_jarvis_db(self.db_path)
        try:
            row = self._find_task_row(conn, task_id=task_id, query=query)
            if row is None:
                return {"deleted": False}
            tid = int(row["id"])
            title = str(row["title"])
            conn.execute("DELETE FROM tasks WHERE id = ?", (tid,))
            conn.commit()
            return {"deleted": True, "id": tid, "title": title}
        finally:
            conn.close()

    def clear_done(self) -> dict[str, Any]:
        conn = connect_jarvis_db(self.db_path)
        try:
            cur = conn.execute("DELETE FROM tasks WHERE status = 'done'")
            conn.commit()
            return {"deleted_count": cur.rowcount}
        finally:
            conn.close()

    def stats(self) -> dict[str, int]:
        conn = connect_jarvis_db(self.db_path)
        try:
            todo = int(conn.execute("SELECT COUNT(*) FROM tasks WHERE status = 'todo'").fetchone()[0])
            done = int(conn.execute("SELECT COUNT(*) FROM tasks WHERE status = 'done'").fetchone()[0])
            return {"todo": todo, "done": done, "total": todo + done}
        finally:
            conn.close()
