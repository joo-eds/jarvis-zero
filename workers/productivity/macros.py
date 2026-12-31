"""Phase 4 macro/routine CRUD, trigger matching, and sequential step expansion."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso

_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")


def _interpolate_value(val: Any, variables: dict[str, Any]) -> Any:
    if isinstance(val, str):
        return _VAR_RE.sub(lambda m: str(variables.get(m.group(1), m.group(0))), val)
    if isinstance(val, list):
        return [_interpolate_value(item, variables) for item in val]
    if isinstance(val, dict):
        return {k: _interpolate_value(v, variables) for k, v in val.items()}
    return val


def _row_to_macro(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "trigger_phrase": str(row["trigger_phrase"]),
        "steps": json.loads(row["steps_json"]),
        "enabled": bool(row["enabled"]),
        "created_at": str(row["created_at"]),
    }


class MacroManager:
    """SQLite-backed CRUD & step expander for user-defined voice/GUI macros."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        init_jarvis_db(self.db_path)

    def create_macro(
        self,
        trigger_phrase: str,
        steps: list[Any],
        *,
        enabled: bool = True,
    ) -> dict[str, Any]:
        phrase = (trigger_phrase or "").strip().lower()
        if not phrase:
            raise ValueError("trigger_phrase must not be empty")
        if not isinstance(steps, list) or not steps:
            raise ValueError("steps must be a non-empty list")

        steps_json = json.dumps(steps, ensure_ascii=False)
        now = utc_now_iso()
        conn = connect_jarvis_db(self.db_path)
        try:
            conn.execute(
                """
                INSERT INTO macros (trigger_phrase, steps_json, enabled, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(trigger_phrase) DO UPDATE SET
                    steps_json = excluded.steps_json,
                    enabled = excluded.enabled
                """,
                (phrase, steps_json, 1 if enabled else 0, now),
            )
            conn.commit()
            row = conn.execute(
                "SELECT id, trigger_phrase, steps_json, enabled, created_at FROM macros WHERE trigger_phrase = ?",
                (phrase,),
            ).fetchone()
            return _row_to_macro(row)
        finally:
            conn.close()

    def list_macros(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        conn = connect_jarvis_db(self.db_path)
        try:
            sql = "SELECT id, trigger_phrase, steps_json, enabled, created_at FROM macros"
            if enabled_only:
                sql += " WHERE enabled = 1"
            sql += " ORDER BY id ASC"
            rows = conn.execute(sql).fetchall()
            return [_row_to_macro(r) for r in rows]
        finally:
            conn.close()

    def get_macro(
        self,
        *,
        macro_id: int | None = None,
        trigger_phrase: str | None = None,
    ) -> dict[str, Any] | None:
        conn = connect_jarvis_db(self.db_path)
        try:
            if macro_id is not None:
                row = conn.execute(
                    "SELECT id, trigger_phrase, steps_json, enabled, created_at FROM macros WHERE id = ?",
                    (int(macro_id),),
                ).fetchone()
            elif trigger_phrase is not None:
                row = conn.execute(
                    "SELECT id, trigger_phrase, steps_json, enabled, created_at FROM macros WHERE lower(trigger_phrase) = ?",
                    (trigger_phrase.strip().lower(),),
                ).fetchone()
            else:
                raise ValueError("Specify macro_id or trigger_phrase")
            return _row_to_macro(row) if row else None
        finally:
            conn.close()

    def toggle_macro(
        self,
        *,
        macro_id: int | None = None,
        trigger_phrase: str | None = None,
        enabled: bool = True,
    ) -> dict[str, Any]:
        conn = connect_jarvis_db(self.db_path)
        try:
            val = 1 if enabled else 0
            if macro_id is not None:
                cur = conn.execute("UPDATE macros SET enabled = ? WHERE id = ?", (val, int(macro_id)))
            elif trigger_phrase is not None:
                cur = conn.execute(
                    "UPDATE macros SET enabled = ? WHERE lower(trigger_phrase) = ?",
                    (val, trigger_phrase.strip().lower()),
                )
            else:
                raise ValueError("Specify macro_id or trigger_phrase")
            conn.commit()
            if cur.rowcount == 0:
                raise KeyError("Macro not found")
            return self.get_macro(macro_id=macro_id, trigger_phrase=trigger_phrase) or {}
        finally:
            conn.close()

    def delete_macro(
        self,
        *,
        macro_id: int | None = None,
        trigger_phrase: str | None = None,
    ) -> dict[str, Any]:
        conn = connect_jarvis_db(self.db_path)
        try:
            if macro_id is not None:
                cur = conn.execute("DELETE FROM macros WHERE id = ?", (int(macro_id),))
            elif trigger_phrase is not None:
                cur = conn.execute(
                    "DELETE FROM macros WHERE lower(trigger_phrase) = ?",
                    (trigger_phrase.strip().lower(),),
                )
            else:
                raise ValueError("Specify macro_id or trigger_phrase")
            conn.commit()
            return {"deleted": cur.rowcount > 0, "deleted_count": cur.rowcount}
        finally:
            conn.close()

    def expand_macro(
        self,
        trigger_phrase: str,
        *,
        variables: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        macro = self.get_macro(trigger_phrase=trigger_phrase)
        if not macro or not macro["enabled"]:
            return {"matched": False, "trigger_phrase": trigger_phrase, "steps": []}

        vars_map = variables or {}
        expanded_steps = [_interpolate_value(step, vars_map) for step in macro["steps"]]
        return {
            "matched": True,
            "macro_id": macro["id"],
            "trigger_phrase": macro["trigger_phrase"],
            "steps": expanded_steps,
        }

    def execute_macro(
        self,
        trigger_phrase: str,
        *,
        step_executor: Callable[[Any], Any] | None = None,
        variables: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        expanded = self.expand_macro(trigger_phrase, variables=variables)
        if not expanded["matched"]:
            return {"matched": False, "executed": False, "trigger_phrase": trigger_phrase, "results": []}

        results: list[dict[str, Any]] = []
        for idx, step in enumerate(expanded["steps"], start=1):
            if step_executor is not None:
                out = step_executor(step)
                results.append({"step_index": idx, "step": step, "status": "ok", "output": out})
            else:
                results.append({"step_index": idx, "step": step, "status": "planned", "output": None})

        return {
            "matched": True,
            "executed": True,
            "macro_id": expanded["macro_id"],
            "trigger_phrase": expanded["trigger_phrase"],
            "step_count": len(expanded["steps"]),
            "results": results,
        }
