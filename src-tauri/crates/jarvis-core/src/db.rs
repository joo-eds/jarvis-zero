use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use std::path::Path;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum DbError {
    #[error("SQLite error: {0}")]
    Sql(#[from] rusqlite::Error),
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ActionLogEntry {
    pub id: i64,
    pub command_text: String,
    pub status: String,
    pub duration_ms: i64,
    pub error_message: Option<String>,
    pub undo_state: Option<String>,
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VaultCard {
    pub id: i64,
    pub title: String,
    pub path: String,
    pub category: String,
    pub size_bytes: i64,
    pub updated_at: String,
    pub pinned: bool,
}

pub struct JarvisDb {
    conn: Connection,
}

impl JarvisDb {
    pub fn open(path: &Path) -> Result<Self, DbError> {
        if let Some(parent) = path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let conn = Connection::open(path)?;
        conn.pragma_update(None, "journal_mode", "WAL")?;
        conn.pragma_update(None, "busy_timeout", 5000i64)?;
        conn.pragma_update(None, "foreign_keys", "ON")?;
        let db = Self { conn };
        db.init_schema()?;
        Ok(db)
    }

    fn init_schema(&self) -> Result<(), DbError> {
        self.conn.execute_batch(
            "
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
            ",
        )?;
        Ok(())
    }

    pub fn journal_mode(&self) -> Result<String, DbError> {
        Ok(self
            .conn
            .query_row("PRAGMA journal_mode;", [], |r| r.get(0))?)
    }

    pub fn log_action(
        &self,
        command_text: &str,
        status: &str,
        duration_ms: i64,
        error_message: Option<&str>,
        undo_state: Option<&str>,
    ) -> Result<i64, DbError> {
        self.conn.execute(
            "INSERT INTO action_log (command_text, status, duration_ms, error_message, undo_state)
             VALUES (?1, ?2, ?3, ?4, ?5)",
            params![command_text, status, duration_ms, error_message, undo_state],
        )?;
        Ok(self.conn.last_insert_rowid())
    }

    pub fn recent_actions(&self, limit: usize) -> Result<Vec<ActionLogEntry>, DbError> {
        let mut stmt = self.conn.prepare(
            "SELECT id, command_text, status, duration_ms, error_message, undo_state, created_at
             FROM action_log ORDER BY id DESC LIMIT ?1",
        )?;
        let rows = stmt.query_map(params![limit as i64], |r| {
            Ok(ActionLogEntry {
                id: r.get(0)?,
                command_text: r.get(1)?,
                status: r.get(2)?,
                duration_ms: r.get(3)?,
                error_message: r.get(4)?,
                undo_state: r.get(5)?,
                created_at: r.get(6)?,
            })
        })?;
        Ok(rows.collect::<Result<Vec<_>, _>>()?)
    }

    pub fn upsert_file_entry(
        &self,
        title: &str,
        file_path: &str,
        category: &str,
        size_bytes: i64,
    ) -> Result<(), DbError> {
        self.conn.execute(
            "INSERT INTO file_index (title, file_path, category, size_bytes, indexed_at)
             VALUES (?1, ?2, ?3, ?4, datetime('now'))
             ON CONFLICT(file_path) DO UPDATE SET
               title = excluded.title,
               category = excluded.category,
               size_bytes = excluded.size_bytes,
               indexed_at = datetime('now')",
            params![title, file_path, category, size_bytes],
        )?;
        Ok(())
    }

    pub fn list_vault_cards(&self, limit: usize) -> Result<Vec<VaultCard>, DbError> {
        let mut stmt = self.conn.prepare(
            "SELECT id, title, file_path, category, size_bytes, indexed_at, pinned
             FROM file_index ORDER BY pinned DESC, id DESC LIMIT ?1",
        )?;
        let rows = stmt.query_map(params![limit as i64], |r| {
            Ok(VaultCard {
                id: r.get(0)?,
                title: r.get(1)?,
                path: r.get(2)?,
                category: r.get(3)?,
                size_bytes: r.get(4)?,
                updated_at: r.get(5)?,
                pinned: r.get::<_, i64>(6)? != 0,
            })
        })?;
        Ok(rows.collect::<Result<Vec<_>, _>>()?)
    }

    pub fn search_notes_fts(&self, query: &str) -> Result<Vec<(i64, String, String)>, DbError> {
        let mut stmt = self.conn.prepare(
            "SELECT n.id, n.title, n.tags
             FROM notes_fts f JOIN notes n ON n.id = f.rowid
             WHERE notes_fts MATCH ?1 ORDER BY rank LIMIT 20",
        )?;
        let rows = stmt.query_map(params![query], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?;
        Ok(rows.collect::<Result<Vec<_>, _>>()?)
    }

    pub fn insert_note(
        &self,
        title: &str,
        file_path: &str,
        tags: &str,
        preview: &str,
    ) -> Result<i64, DbError> {
        self.conn.execute(
            "INSERT INTO notes (title, file_path, tags, content_preview) VALUES (?1, ?2, ?3, ?4)",
            params![title, file_path, tags, preview],
        )?;
        Ok(self.conn.last_insert_rowid())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn creates_full_schema_wal_and_fts5_search() {
        let db_path =
            std::env::temp_dir().join(format!("jarvis_db_test_{}.db", std::process::id()));
        let _ = std::fs::remove_file(&db_path);

        let db = JarvisDb::open(&db_path).expect("open db");
        assert_eq!(db.journal_mode().unwrap().to_lowercase(), "wal");

        db.insert_note(
            "Catatan Rapat Arsitektur",
            "Vault/notes/rapat.md",
            "#kerja #jarvis",
            "Evaluasi Tauri v2 dan detector prok prok MFCC",
        )
        .expect("insert note");

        let hits = db.search_notes_fts("MFCC").expect("fts query");
        assert_eq!(hits.len(), 1);
        assert_eq!(hits[0].1, "Catatan Rapat Arsitektur");

        let id = db
            .log_action("test clap", "ok", 14, None, None)
            .expect("log action");
        assert!(id > 0);
        let actions = db.recent_actions(5).expect("recent actions");
        assert_eq!(actions.len(), 1);
        assert_eq!(actions[0].command_text, "test clap");

        db.upsert_file_entry("Blueprint", "Vault/docs/blueprint.md", "doc", 14200)
            .expect("upsert file");
        db.upsert_file_entry("RenamedBlueprint", "Vault/docs/blueprint.md", "doc", 15000)
            .expect("update file via conflict");
        let cards = db.list_vault_cards(10).expect("list cards");
        assert_eq!(cards.len(), 1);
        assert_eq!(cards[0].title, "RenamedBlueprint");

        let _ = std::fs::remove_file(&db_path);
    }
}
