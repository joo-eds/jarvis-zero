use std::env;
use std::fs;
use std::path::{Path, PathBuf};

pub const VAULT_SUBDIRS: &[&str] = &["notes", "screenshots", "docs", "clips", "exports", "trash"];

#[derive(Debug, Clone)]
pub struct JarvisPaths {
    pub root: PathBuf,
    pub config_dir: PathBuf,
    pub data_dir: PathBuf,
    pub skills_dir: PathBuf,
    pub models_dir: PathBuf,
    pub vault_dir: PathBuf,
    pub settings_db: PathBuf,
    pub jarvis_db: PathBuf,
    pub clap_profile: PathBuf,
    pub oauth_vault: PathBuf,
}

impl JarvisPaths {
    pub fn from_root(root: impl Into<PathBuf>) -> Self {
        let root = root.into();
        let config_dir = root.join("config");
        let data_dir = root.join("data");
        let vault_dir = root.join("Vault");
        Self {
            settings_db: config_dir.join("settings.sqlite"),
            jarvis_db: data_dir.join("jarvis.db"),
            clap_profile: config_dir.join("clap_profile.json"),
            oauth_vault: data_dir.join("oauth.vault"),
            skills_dir: root.join("skills"),
            models_dir: root.join("models"),
            config_dir,
            data_dir,
            vault_dir,
            root,
        }
    }

    pub fn resolve() -> std::io::Result<Self> {
        let root = if let Ok(override_dir) = env::var("JARVIS_DATA_DIR") {
            PathBuf::from(override_dir)
        } else if cfg!(target_os = "windows") {
            let base = env::var("LOCALAPPDATA")
                .map(PathBuf::from)
                .unwrap_or_else(|_| PathBuf::from("."));
            base.join("JarvisZero")
        } else {
            let base = env::var("XDG_DATA_HOME")
                .map(PathBuf::from)
                .or_else(|_| env::var("HOME").map(|h| PathBuf::from(h).join(".local").join("share")))
                .unwrap_or_else(|_| PathBuf::from("."));
            base.join("jarvis-zero")
        };

        let paths = Self::from_root(root);
        paths.ensure_dirs()?;
        Ok(paths)
    }

    pub fn ensure_dirs(&self) -> std::io::Result<()> {
        for dir in [
            &self.root,
            &self.config_dir,
            &self.data_dir,
            &self.skills_dir,
            &self.models_dir,
            &self.vault_dir,
        ] {
            fs::create_dir_all(dir)?;
        }
        for sub in VAULT_SUBDIRS {
            fs::create_dir_all(self.vault_dir.join(sub))?;
        }
        Ok(())
    }

    pub fn vault_subdir(&self, name: &str) -> PathBuf {
        self.vault_dir.join(name)
    }

    pub fn exists_in_vault(&self, rel: &Path) -> bool {
        self.vault_dir.join(rel).exists()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn creates_all_required_directories() {
        let tmp = std::env::temp_dir().join(format!("jarvis_paths_test_{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        let paths = JarvisPaths::from_root(&tmp);
        paths.ensure_dirs().expect("ensure_dirs must succeed");

        assert!(paths.config_dir.is_dir());
        assert!(paths.data_dir.is_dir());
        assert!(paths.skills_dir.is_dir());
        assert!(paths.models_dir.is_dir());
        for sub in VAULT_SUBDIRS {
            assert!(paths.vault_subdir(sub).is_dir(), "missing vault/{sub}");
        }
        assert_eq!(paths.settings_db, paths.config_dir.join("settings.sqlite"));
        assert_eq!(paths.jarvis_db, paths.data_dir.join("jarvis.db"));
        assert_eq!(paths.clap_profile, paths.config_dir.join("clap_profile.json"));
        let _ = fs::remove_dir_all(&tmp);
    }
}
