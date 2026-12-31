"""Cross-platform local storage path resolver matching jarvis-core/src/paths.rs."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

VAULT_SUBDIRS = ("notes", "screenshots", "docs", "clips", "exports", "trash")


@dataclass(frozen=True)
class JarvisPaths:
    root: Path
    config_dir: Path
    data_dir: Path
    skills_dir: Path
    models_dir: Path
    vault_dir: Path
    settings_db: Path
    jarvis_db: Path
    clap_profile: Path
    oauth_vault: Path

    def ensure_dirs(self) -> None:
        for directory in (
            self.root,
            self.config_dir,
            self.data_dir,
            self.skills_dir,
            self.models_dir,
            self.vault_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        for sub in VAULT_SUBDIRS:
            (self.vault_dir / sub).mkdir(parents=True, exist_ok=True)


def resolve_paths() -> JarvisPaths:
    """Resolve JARVIS Zero local data directories cleanly across Windows and Linux."""
    override = os.environ.get("JARVIS_DATA_DIR")
    if override:
        root = Path(override).expanduser().resolve()
    elif sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA")
        base = Path(local_app) if local_app else Path.home() / "AppData" / "Local"
        root = base / "JarvisZero"
    else:
        xdg = os.environ.get("XDG_DATA_HOME")
        base = Path(xdg) if xdg else Path.home() / ".local" / "share"
        root = base / "jarvis-zero"

    config_dir = root / "config"
    data_dir = root / "data"
    paths = JarvisPaths(
        root=root,
        config_dir=config_dir,
        data_dir=data_dir,
        skills_dir=root / "skills",
        models_dir=root / "models",
        vault_dir=root / "Vault",
        settings_db=config_dir / "settings.sqlite",
        jarvis_db=data_dir / "jarvis.db",
        clap_profile=config_dir / "clap_profile.json",
        oauth_vault=data_dir / "oauth.vault",
    )
    paths.ensure_dirs()
    return paths
