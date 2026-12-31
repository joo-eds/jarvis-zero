"""TDD tests for Milestone M0 — Shared Foundation (paths, rpc, db_schema)."""

from __future__ import annotations

import io
import json
import re
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest

from workers.common.db_schema import (
    DEFAULT_SETTINGS,
    connect_jarvis_db,
    connect_settings_db,
    init_jarvis_db,
    init_settings_db,
    prune_context_history,
    prune_workflow_runs,
    utc_now_iso,
)
from workers.common.paths import VAULT_SUBDIRS, JarvisPaths, resolve_paths
from workers.common.rpc import JsonRpcServer, log_stderr


def test_resolve_paths_includes_oauth_vault_and_vault_subdirs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom_root = tmp_path / "jarvis_root"
    monkeypatch.setenv("JARVIS_DATA_DIR", str(custom_root))

    paths = resolve_paths()
    assert isinstance(paths, JarvisPaths)
    assert paths.root == custom_root.resolve()
    assert paths.config_dir == paths.root / "config"
    assert paths.data_dir == paths.root / "data"
    assert paths.skills_dir == paths.root / "skills"
    assert paths.models_dir == paths.root / "models"
    assert paths.vault_dir == paths.root / "Vault"
    assert paths.settings_db == paths.config_dir / "settings.sqlite"
    assert paths.jarvis_db == paths.data_dir / "jarvis.db"
    assert paths.clap_profile == paths.config_dir / "clap_profile.json"
    assert paths.oauth_vault == paths.data_dir / "oauth.vault"

    for dir_path in (
        paths.root,
        paths.config_dir,
        paths.data_dir,
        paths.skills_dir,
        paths.models_dir,
        paths.vault_dir,
    ):
        assert dir_path.is_dir()

    for sub in VAULT_SUBDIRS:
        assert (paths.vault_dir / sub).is_dir()


def test_init_jarvis_db_pragmas_tables_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "jarvis.db"
    init_jarvis_db(db_path)
    # Must be idempotent when invoked a second time
    init_jarvis_db(db_path)

    conn = connect_jarvis_db(db_path)
    try:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        busy = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        assert str(mode).lower() == "wal"
        assert int(busy) == 5000
        assert int(fk) == 1

        rows = conn.execute(
            "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'trigger')"
        ).fetchall()
        objects = {(r["name"], r["type"]) for r in rows}

        expected_tables = [
            "notes",
            "notes_fts",
            "reminders",
            "clipboard_items",
            "clip_fts",
            "file_index",
            "file_fts",
            "action_log",
            "macros",
            "web_monitors",
            "app_aliases",
            "knowledge_chunks",
            "knowledge_fts",
            "knowledge_vectors",
            "knowledge_links",
            "automation_rules",
            "focus_sessions",
            "workspace_snapshots",
            "workflows",
            "workflow_runs",
            "speaker_profiles",
            "skill_registry",
            "context_history",
        ]
        for tbl in expected_tables:
            assert (tbl, "table") in objects, f"Missing table {tbl}"

        for trig in (
            "notes_ai",
            "notes_ad",
            "notes_au",
            "clip_ai",
            "clip_ad",
            "file_ai",
            "file_ad",
            "file_au",
            "knowledge_ai",
            "knowledge_ad",
            "knowledge_au",
        ):
            assert (trig, "trigger") in objects, f"Missing trigger {trig}"
    finally:
        conn.close()


def test_file_au_trigger_syncs_fts5_on_conflict_do_update(tmp_path: Path) -> None:
    db_path = tmp_path / "jarvis.db"
    init_jarvis_db(db_path)

    conn = connect_jarvis_db(db_path)
    try:
        conn.execute(
            "INSERT INTO file_index (title, file_path, category, size_bytes) VALUES (?, ?, ?, ?)",
            ("AlphaProposal", "Vault/docs/proposal.md", "doc", 100),
        )
        conn.commit()

        hits = conn.execute(
            "SELECT rowid, title FROM file_fts WHERE file_fts MATCH 'AlphaProposal'"
        ).fetchall()
        assert len(hits) == 1

        # Update via ON CONFLICT DO UPDATE; file_au must delete old token and index new token
        conn.execute(
            """
            INSERT INTO file_index (title, file_path, category, size_bytes)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(file_path) DO UPDATE SET
                title = excluded.title,
                category = excluded.category,
                size_bytes = excluded.size_bytes
            """,
            ("OmegaFinalReport", "Vault/docs/proposal.md", "doc", 250),
        )
        conn.commit()

        old_hits = conn.execute(
            "SELECT rowid FROM file_fts WHERE file_fts MATCH 'AlphaProposal'"
        ).fetchall()
        new_hits = conn.execute(
            "SELECT rowid, title FROM file_fts WHERE file_fts MATCH 'OmegaFinalReport'"
        ).fetchall()
        assert len(old_hits) == 0
        assert len(new_hits) == 1
        assert new_hits[0]["title"] == "OmegaFinalReport"
    finally:
        conn.close()


def test_knowledge_vectors_cascade_delete_and_fts_sync(tmp_path: Path) -> None:
    db_path = tmp_path / "jarvis.db"
    init_jarvis_db(db_path)

    conn = connect_jarvis_db(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO knowledge_chunks (file_path, chunk_index, heading, content, tags, mtime_ns, sha256)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            ("Vault/notes/arc.md", 0, "Reactor", "Arc reactor telemetry output", "#jarvis", 123, "abc"),
        )
        chunk_id = cur.lastrowid
        conn.execute(
            "INSERT INTO knowledge_vectors (chunk_id, dim, vector_blob) VALUES (?, ?, ?)",
            (chunk_id, 4, b"\x00" * 16),
        )
        conn.commit()

        assert conn.execute("SELECT COUNT(*) FROM knowledge_vectors").fetchone()[0] == 1
        assert (
            len(
                conn.execute(
                    "SELECT rowid FROM knowledge_fts WHERE knowledge_fts MATCH 'telemetry'"
                ).fetchall()
            )
            == 1
        )

        # Deleting parent chunk must cascade-delete knowledge_vectors and clean knowledge_fts
        conn.execute("DELETE FROM knowledge_chunks WHERE id = ?", (chunk_id,))
        conn.commit()

        assert conn.execute("SELECT COUNT(*) FROM knowledge_vectors").fetchone()[0] == 0
        assert (
            len(
                conn.execute(
                    "SELECT rowid FROM knowledge_fts WHERE knowledge_fts MATCH 'telemetry'"
                ).fetchall()
            )
            == 0
        )
    finally:
        conn.close()


def test_pruning_helpers_and_utc_now_iso_and_settings_db(tmp_path: Path) -> None:
    ts = utc_now_iso()
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$", ts)

    db_path = tmp_path / "jarvis.db"
    init_jarvis_db(db_path)
    conn = connect_jarvis_db(db_path)
    try:
        for i in range(65):
            conn.execute(
                "INSERT INTO context_history (item_type, title, payload_json, created_at) VALUES (?, ?, ?, ?)",
                ("note", f"Item {i}", json.dumps({"idx": i}), ts),
            )
        conn.commit()
        deleted = prune_context_history(conn, max_rows=50)
        assert deleted == 15
        rows = conn.execute("SELECT title FROM context_history ORDER BY id ASC").fetchall()
        assert len(rows) == 50
        assert rows[0]["title"] == "Item 15"
        assert rows[-1]["title"] == "Item 64"

        for i in range(215):
            conn.execute(
                "INSERT INTO workflow_runs (workflow_id, status, trace_json, started_at) VALUES (?, ?, ?, ?)",
                (1, "ok", "[]", ts),
            )
        conn.commit()
        deleted_runs = prune_workflow_runs(conn, max_rows=200)
        assert deleted_runs == 15
        assert conn.execute("SELECT COUNT(*) FROM workflow_runs").fetchone()[0] == 200
    finally:
        conn.close()

    settings_path = tmp_path / "config" / "settings.sqlite"
    init_settings_db(settings_path)
    init_settings_db(settings_path)
    sconn = connect_settings_db(settings_path)
    try:
        assert str(sconn.execute("PRAGMA journal_mode;").fetchone()[0]).lower() == "wal"
        assert int(sconn.execute("PRAGMA busy_timeout;").fetchone()[0]) == 5000
        assert int(sconn.execute("PRAGMA foreign_keys;").fetchone()[0]) == 1
        row = sconn.execute("SELECT value_json FROM settings WHERE key='global'").fetchone()
        assert row is not None
        loaded = json.loads(row["value_json"])
        for k, v in DEFAULT_SETTINGS.items():
            assert loaded[k] == v
    finally:
        sconn.close()


def test_rpc_server_worker_name_logging_and_stop_event_on_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stderr_buf = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr_buf)

    log_stderr("default prefix")
    log_stderr("custom prefix", worker="stt_parser")
    logged = stderr_buf.getvalue()
    assert "[audio_wake] default prefix" in logged
    assert "[stt_parser] custom prefix" in logged

    stderr_buf.truncate(0)
    stderr_buf.seek(0)
    stdout_buf = io.StringIO()
    stdin_buf = io.StringIO(
        "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "boom", "params": {}}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "shutdown", "params": {}}),
            ]
        )
        + "\n"
    )
    monkeypatch.setattr(sys, "stdout", stdout_buf)
    monkeypatch.setattr(sys, "stdin", stdin_buf)

    stop_event = threading.Event()
    worker_exited = threading.Event()

    def bg_loop() -> None:
        stop_event.wait(timeout=2.0)
        worker_exited.set()

    bg_thread = threading.Thread(target=bg_loop, daemon=True)
    bg_thread.start()

    srv = JsonRpcServer(worker_name="knowledge_worker", stop_event=stop_event)

    def _boom(_params: dict) -> dict:
        raise RuntimeError("kaboom")

    srv.register("boom", _boom)

    t0 = time.monotonic()
    srv.serve_forever()
    assert stop_event.is_set()
    assert worker_exited.wait(timeout=0.1)
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    assert elapsed_ms < 100.0

    assert "[knowledge_worker] RPC handler exception: kaboom" in stderr_buf.getvalue()
    out_lines = [json.loads(line) for line in stdout_buf.getvalue().splitlines() if line.strip()]
    assert out_lines[0]["id"] == 1
    assert out_lines[0]["error"]["code"] == -32000
    assert out_lines[1]["id"] == 2
    assert out_lines[1]["result"] == {"bye": True}


def test_rpc_server_eof_sets_stop_event(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    stop_event = threading.Event()
    srv = JsonRpcServer(worker_name="eof_worker", stop_event=stop_event)
    srv.serve_forever()
    assert stop_event.is_set()
    assert srv.stop_event is stop_event
    assert srv.should_stop() is True


def test_no_print_statements_in_workers_common() -> None:
    common_dir = Path(__file__).resolve().parents[1] / "common"
    for py_file in common_dir.glob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        assert "print(" not in text, f"Found forbidden print() in {py_file}"
