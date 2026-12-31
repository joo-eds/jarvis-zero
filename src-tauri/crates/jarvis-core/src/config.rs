use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use std::path::Path;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum ConfigError {
    #[error("SQLite error: {0}")]
    Sql(#[from] rusqlite::Error),
    #[error("Serialization error: {0}")]
    Json(#[from] serde_json::Error),
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(default)]
pub struct JarvisSettings {
    pub sensitivity_multiplier: f64,
    pub adaptive_noise_floor: bool,
    pub min_interval_ms: f64,
    pub max_interval_ms: f64,
    pub cooldown_ms: f64,
    pub loopback_suppression: bool,
    pub fallback_hotkey: String,
    pub autostart_windows: bool,
    pub stt_model: String,
    pub silence_timeout_s: f64,
    pub theme_variant: String,
    pub tts_muted: bool,
    pub mic_muted: bool,
    pub sfx_enabled: bool,
    pub focus_pomodoro_min: u32,
    pub focus_break_min: u32,
    pub speaker_verify_enabled: bool,
    pub triple_clap_enabled: bool,
    pub triple_clap_command: String,
    pub proactive_rules_enabled: bool,
    pub clipboard_poll_ms: u32,
    // v2.0 settings
    pub mic_device_index: Option<i32>,
    pub wakeword_enabled: bool,
    pub wakeword_phrase: String,
    pub onboarding_completed: bool,
    pub clap_sensitivity_preset: String,
    pub developer_mode: bool,
}

impl Default for JarvisSettings {
    fn default() -> Self {
        Self {
            sensitivity_multiplier: 3.2,
            adaptive_noise_floor: true,
            min_interval_ms: 120.0,
            max_interval_ms: 850.0,
            cooldown_ms: 1200.0,
            loopback_suppression: true,
            fallback_hotkey: "Ctrl+Alt+Space".to_string(),
            autostart_windows: true,
            stt_model: "base".to_string(),
            silence_timeout_s: 2.2,
            theme_variant: "minimal-glass".to_string(),
            tts_muted: true,
            mic_muted: false,
            sfx_enabled: true,
            focus_pomodoro_min: 25,
            focus_break_min: 5,
            speaker_verify_enabled: false,
            triple_clap_enabled: true,
            triple_clap_command: "screenshot".to_string(),
            proactive_rules_enabled: true,
            clipboard_poll_ms: 600,
            mic_device_index: None,
            wakeword_enabled: false,
            wakeword_phrase: "hey jarvis".to_string(),
            onboarding_completed: false,
            clap_sensitivity_preset: "balanced".to_string(),
            developer_mode: false,
        }
    }
}

impl JarvisSettings {
    pub fn sanitized(mut self) -> Self {
        self.sensitivity_multiplier = self.sensitivity_multiplier.clamp(1.8, 12.0);
        self.min_interval_ms = self.min_interval_ms.clamp(80.0, 400.0);
        self.max_interval_ms = self
            .max_interval_ms
            .clamp(self.min_interval_ms + 100.0, 1200.0);
        self.cooldown_ms = self.cooldown_ms.clamp(300.0, 5000.0);
        self.silence_timeout_s = self.silence_timeout_s.clamp(1.0, 4.0);
        if !matches!(self.stt_model.as_str(), "tiny" | "base" | "small" | "medium") {
            self.stt_model = "base".to_string();
        }
        if !matches!(
            self.clap_sensitivity_preset.as_str(),
            "relaxed" | "balanced" | "strict"
        ) {
            self.clap_sensitivity_preset = "balanced".to_string();
        }
        if self.wakeword_phrase.trim().is_empty() {
            self.wakeword_phrase = "hey jarvis".to_string();
        }
        if self.fallback_hotkey.trim().is_empty() {
            self.fallback_hotkey = "Ctrl+Alt+Space".to_string();
        }
        self.focus_pomodoro_min = self.focus_pomodoro_min.clamp(5, 120);
        self.focus_break_min = self.focus_break_min.clamp(1, 60);
        self.clipboard_poll_ms = self.clipboard_poll_ms.clamp(200, 5000);
        if self.triple_clap_command.trim().is_empty() {
            self.triple_clap_command = "screenshot".to_string();
        }
        self
    }
}

pub struct SettingsStore {
    conn: Connection,
}

impl SettingsStore {
    pub fn open(path: &Path) -> Result<Self, ConfigError> {
        if let Some(parent) = path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let conn = Connection::open(path)?;
        conn.pragma_update(None, "journal_mode", "WAL")?;
        conn.pragma_update(None, "busy_timeout", 5000i64)?;
        conn.execute_batch(
            "CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );",
        )?;
        Ok(Self { conn })
    }

    pub fn load(&self) -> Result<JarvisSettings, ConfigError> {
        let row: Result<String, _> = self.conn.query_row(
            "SELECT value_json FROM settings WHERE key = ?1",
            params!["global"],
            |r| r.get(0),
        );
        match row {
            Ok(json_str) => Ok(serde_json::from_str::<JarvisSettings>(&json_str)?.sanitized()),
            Err(rusqlite::Error::QueryReturnedNoRows) => {
                let defaults = JarvisSettings::default();
                self.save(&defaults)?;
                Ok(defaults)
            }
            Err(err) => Err(ConfigError::Sql(err)),
        }
    }

    pub fn save(&self, settings: &JarvisSettings) -> Result<JarvisSettings, ConfigError> {
        let clean = settings.clone().sanitized();
        let json_str = serde_json::to_string(&clean)?;
        self.conn.execute(
            "INSERT INTO settings (key, value_json, updated_at)
             VALUES (?1, ?2, datetime('now'))
             ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = datetime('now')",
            params!["global", json_str],
        )?;
        Ok(clean)
    }

    pub fn journal_mode(&self) -> Result<String, ConfigError> {
        let mode: String = self
            .conn
            .query_row("PRAGMA journal_mode;", [], |r| r.get(0))?;
        Ok(mode)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn settings_persist_roundtrip_and_sanitize_bounds() {
        let db_path = std::env::temp_dir().join(format!(
            "jarvis_settings_test_{}.sqlite",
            std::process::id()
        ));
        let _ = std::fs::remove_file(&db_path);

        let store = SettingsStore::open(&db_path).expect("open settings");
        assert_eq!(store.journal_mode().unwrap().to_lowercase(), "wal");

        let defaults = store.load().expect("load defaults");
        assert_eq!(defaults.fallback_hotkey, "Ctrl+Alt+Space");
        assert_eq!(defaults.stt_model, "base");
        assert_eq!(defaults.focus_pomodoro_min, 25);
        assert_eq!(defaults.clipboard_poll_ms, 600);
        assert!(defaults.triple_clap_enabled);

        let mut custom = defaults.clone();
        custom.sensitivity_multiplier = 99.0; // must clamp to 12.0
        custom.cooldown_ms = 50.0; // must clamp to 300.0
        custom.stt_model = "huge".to_string(); // must fall back to "base"
        custom.tts_muted = true;
        custom.focus_pomodoro_min = 999; // must clamp to 120
        custom.clipboard_poll_ms = 50; // must clamp to 200

        let saved = store.save(&custom).expect("save custom");
        assert_eq!(saved.sensitivity_multiplier, 12.0);
        assert_eq!(saved.cooldown_ms, 300.0);
        assert_eq!(saved.stt_model, "base");
        assert!(saved.tts_muted);
        assert_eq!(saved.focus_pomodoro_min, 120);
        assert_eq!(saved.clipboard_poll_ms, 200);

        let reloaded = store.load().expect("reload");
        assert_eq!(reloaded, saved);
        let _ = std::fs::remove_file(&db_path);
    }
}
