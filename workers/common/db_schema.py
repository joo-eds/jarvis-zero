"""Canonical SQLite WAL schema, connection helpers, and pruning utilities for JARVIS Zero."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_SETTINGS: dict[str, Any] = {
    "sensitivity_multiplier": 3.2,
    "adaptive_noise_floor": True,
    "min_interval_ms": 120.0,
    "max_interval_ms": 850.0,
    "cooldown_ms": 1200.0,
    "loopback_suppression": True,
    "fallback_hotkey": "Ctrl+Alt+Space",
    "autostart_windows": True,
    "stt_model": "base",
    "silence_timeout_s": 2.2,
    "theme_variant": "minimal-glass",
    "tts_muted": True,
    "mic_muted": False,
    "sfx_enabled": True,
    "focus_pomodoro_min": 25,
    "focus_break_min": 5,
    "speaker_verify_enabled": False,
    "triple_clap_enabled": True,
    "triple_clap_command": "screenshot",
    "proactive_rules_enabled": True,
    "clipboard_poll_ms": 600,
    # v2.0 settings
    "mic_device_index": None,
    "wakeword_enabled": False,
    "wakeword_phrase": "hey jarvis",
    "onboarding_completed": False,
    "clap_sensitivity_preset": "balanced",
    "developer_mode": False,
}

JARVIS_DB_DDL = """
-- Notes + FTS5
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    file_path TEXT NOT NULL UNIQUE,
    tags TEXT NOT NULL DEFAULT '',
    content_preview TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
    title, tags, content_preview, content='notes', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
    INSERT INTO notes_fts(rowid, title, tags, content_preview)
    VALUES (new.id, new.title, new.tags, new.content_preview);
END;
CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, title, tags, content_preview)
    VALUES('delete', old.id, old.title, old.tags, old.content_preview);
END;
CREATE TRIGGER IF NOT EXISTS notes_au AFTER UPDATE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, title, tags, content_preview)
    VALUES('delete', old.id, old.title, old.tags, old.content_preview);
    INSERT INTO notes_fts(rowid, title, tags, content_preview)
    VALUES (new.id, new.title, new.tags, new.content_preview);
END;

-- Reminders
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message TEXT NOT NULL,
    due_at TEXT NOT NULL,
    recurrence_rule TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    linked_path TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_reminders_status_due ON reminders(status, due_at);

-- Clipboard items + FTS5
CREATE TABLE IF NOT EXISTS clipboard_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_type TEXT NOT NULL,
    content_text TEXT NOT NULL DEFAULT '',
    file_path TEXT,
    content_hash TEXT NOT NULL UNIQUE,
    pinned INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE VIRTUAL TABLE IF NOT EXISTS clip_fts USING fts5(
    content_text, content='clipboard_items', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS clip_ai AFTER INSERT ON clipboard_items BEGIN
    INSERT INTO clip_fts(rowid, content_text) VALUES (new.id, new.content_text);
END;
CREATE TRIGGER IF NOT EXISTS clip_ad AFTER DELETE ON clipboard_items BEGIN
    INSERT INTO clip_fts(clip_fts, rowid, content_text)
    VALUES('delete', old.id, old.content_text);
END;

-- File dual index + FTS5 (including AFTER UPDATE trigger)
CREATE TABLE IF NOT EXISTS file_index (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    file_path TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    pinned INTEGER NOT NULL DEFAULT 0,
    indexed_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE VIRTUAL TABLE IF NOT EXISTS file_fts USING fts5(
    title, file_path, category, content='file_index', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS file_ai AFTER INSERT ON file_index BEGIN
    INSERT INTO file_fts(rowid, title, file_path, category)
    VALUES (new.id, new.title, new.file_path, new.category);
END;
CREATE TRIGGER IF NOT EXISTS file_ad AFTER DELETE ON file_index BEGIN
    INSERT INTO file_fts(file_fts, rowid, title, file_path, category)
    VALUES('delete', old.id, old.title, old.file_path, old.category);
END;
CREATE TRIGGER IF NOT EXISTS file_au AFTER UPDATE ON file_index BEGIN
    INSERT INTO file_fts(file_fts, rowid, title, file_path, category)
    VALUES('delete', old.id, old.title, old.file_path, old.category);
    INSERT INTO file_fts(rowid, title, file_path, category)
    VALUES (new.id, new.title, new.file_path, new.category);
END;

-- Action log (with optional undo payload)
CREATE TABLE IF NOT EXISTS action_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    command_text TEXT NOT NULL,
    status TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    undo_state TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Macro routines (Phase 4)
CREATE TABLE IF NOT EXISTS macros (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger_phrase TEXT NOT NULL UNIQUE,
    steps_json TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Web status monitors (Phase 4)
CREATE TABLE IF NOT EXISTS web_monitors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL UNIQUE,
    label TEXT NOT NULL,
    interval_s INTEGER NOT NULL DEFAULT 300,
    last_status INTEGER,
    last_latency_ms INTEGER,
    ssl_expiry TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Installed app aliases (Phase 4)
CREATE TABLE IF NOT EXISTS app_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alias TEXT NOT NULL UNIQUE,
    executable_path TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'start_menu',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Phase 5: Knowledge Engine
CREATE TABLE IF NOT EXISTS knowledge_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    heading TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    mtime_ns INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(file_path, chunk_index)
);
CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_path ON knowledge_chunks(file_path);
CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
    heading, content, tags, content='knowledge_chunks', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS knowledge_ai AFTER INSERT ON knowledge_chunks BEGIN
    INSERT INTO knowledge_fts(rowid, heading, content, tags)
    VALUES (new.id, new.heading, new.content, new.tags);
END;
CREATE TRIGGER IF NOT EXISTS knowledge_ad AFTER DELETE ON knowledge_chunks BEGIN
    INSERT INTO knowledge_fts(knowledge_fts, rowid, heading, content, tags)
    VALUES('delete', old.id, old.heading, old.content, old.tags);
END;
CREATE TRIGGER IF NOT EXISTS knowledge_au AFTER UPDATE ON knowledge_chunks BEGIN
    INSERT INTO knowledge_fts(knowledge_fts, rowid, heading, content, tags)
    VALUES('delete', old.id, old.heading, old.content, old.tags);
    INSERT INTO knowledge_fts(rowid, heading, content, tags)
    VALUES (new.id, new.heading, new.content, new.tags);
END;

CREATE TABLE IF NOT EXISTS knowledge_vectors (
    chunk_id INTEGER PRIMARY KEY REFERENCES knowledge_chunks(id) ON DELETE CASCADE,
    dim INTEGER NOT NULL,
    vector_blob BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS knowledge_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_path TEXT NOT NULL,
    target_ref TEXT NOT NULL,
    link_type TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_knowledge_links_source ON knowledge_links(source_path);
CREATE INDEX IF NOT EXISTS idx_knowledge_links_target ON knowledge_links(target_ref);

-- Phase 6: Automation & Focus Studio
CREATE TABLE IF NOT EXISTS automation_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    trigger_type TEXT NOT NULL,
    trigger_config_json TEXT NOT NULL,
    action_json TEXT NOT NULL,
    cooldown_s INTEGER NOT NULL DEFAULT 60,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_fired_at TEXT
);

CREATE TABLE IF NOT EXISTS focus_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mode TEXT NOT NULL,
    planned_min INTEGER NOT NULL,
    actual_s INTEGER NOT NULL DEFAULT 0,
    distractions INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    apps_json TEXT NOT NULL,
    urls_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS workflows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    trigger_phrase TEXT NOT NULL DEFAULT '',
    nodes_json TEXT NOT NULL,
    edges_json TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS workflow_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    trace_json TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_workflow_runs_wf ON workflow_runs(workflow_id, id DESC);

-- Phase 7: Speaker ID, Skills SDK, Persistent Context
CREATE TABLE IF NOT EXISTS speaker_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    speaker_id TEXT NOT NULL UNIQUE,
    centroid_json TEXT NOT NULL,
    threshold REAL NOT NULL,
    samples_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS skill_registry (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id TEXT NOT NULL UNIQUE,
    manifest_json TEXT NOT NULL,
    permissions_json TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS context_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_type TEXT NOT NULL,
    title TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- v2.0: Self-learning NLU corrections, personal memory, and simple Routines
CREATE TABLE IF NOT EXISTS nlu_corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phrase TEXT NOT NULL UNIQUE,
    normalized_phrase TEXT NOT NULL,
    target_intent TEXT NOT NULL,
    target_slots_json TEXT NOT NULL DEFAULT '{}',
    hit_count INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS user_memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL DEFAULT 'preference',
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS routines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    trigger_phrase TEXT NOT NULL DEFAULT '',
    trigger_type TEXT NOT NULL DEFAULT 'voice',
    trigger_config_json TEXT NOT NULL DEFAULT '{}',
    steps_json TEXT NOT NULL DEFAULT '[]',
    icon TEXT NOT NULL DEFAULT 'zap',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_run_at TEXT,
    last_run_summary TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- v3.0: Persistent Task / To-Do manager
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'normal',
    status TEXT NOT NULL DEFAULT 'todo',
    due_at TEXT,
    tags_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, id DESC);
"""

SETTINGS_DB_DDL = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def utc_now_iso() -> str:
    """Return canonical UTC ISO-8601 timestamp (YYYY-MM-DDTHH:MM:SSZ)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _configure_connection(conn: sqlite3.Connection) -> sqlite3.Connection:
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def connect_jarvis_db(db_path: Path) -> sqlite3.Connection:
    """Open a thread-safe WAL SQLite connection to jarvis.db."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=5.0, check_same_thread=False)
    return _configure_connection(conn)


def connect_settings_db(db_path: Path) -> sqlite3.Connection:
    """Open a thread-safe WAL SQLite connection to settings.sqlite."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=5.0, check_same_thread=False)
    return _configure_connection(conn)


def init_jarvis_db(db_path: Path) -> None:
    """Idempotently initialize all Phase 1-7 tables, FTS5 virtual tables, and triggers."""
    conn = connect_jarvis_db(db_path)
    try:
        conn.executescript(JARVIS_DB_DDL)
        conn.commit()
    finally:
        conn.close()


def init_settings_db(db_path: Path) -> None:
    """Idempotently initialize settings.sqlite and seed default global settings."""
    conn = connect_settings_db(db_path)
    try:
        conn.executescript(SETTINGS_DB_DDL)
        row = conn.execute("SELECT value_json FROM settings WHERE key='global'").fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO settings (key, value_json, updated_at) VALUES ('global', ?, ?)",
                (json.dumps(DEFAULT_SETTINGS), utc_now_iso()),
            )
        conn.commit()
    finally:
        conn.close()


def prune_context_history(conn: sqlite3.Connection, max_rows: int = 50) -> int:
    """Prune context_history to keep at most the latest `max_rows` rows."""
    keep = max(0, int(max_rows))
    cur = conn.execute(
        """
        DELETE FROM context_history
        WHERE id NOT IN (
            SELECT id FROM context_history ORDER BY id DESC LIMIT ?
        )
        """,
        (keep,),
    )
    conn.commit()
    return cur.rowcount


def prune_workflow_runs(conn: sqlite3.Connection, max_rows: int = 200) -> int:
    """Prune workflow_runs to keep at most the latest `max_rows` rows."""
    keep = max(0, int(max_rows))
    cur = conn.execute(
        """
        DELETE FROM workflow_runs
        WHERE id NOT IN (
            SELECT id FROM workflow_runs ORDER BY id DESC LIMIT ?
        )
        """,
        (keep,),
    )
    conn.commit()
    return cur.rowcount
