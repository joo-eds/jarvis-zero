"""Phase 7 Plugin SDK: manifest discovery, permission allowlist enforcement, and skill execution."""

from __future__ import annotations

import importlib.util
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso

ALLOWED_PERMISSIONS: frozenset[str] = frozenset(
    {
        "fs.vault_read",
        "fs.vault_write",
        "net.http",
        "os.clipboard_read",
        "os.notify",
    }
)


class ManifestError(ValueError):
    """Raised when a skill manifest fails schema or permission validation."""


class SkillPermissionError(PermissionError):
    """Raised when a skill attempts an operation outside its granted permissions."""


@dataclass
class SkillManifest:
    id: str
    name: str
    version: str
    description: str
    permissions: list[str]
    commands: list[dict[str, Any]]
    entrypoint: str
    skill_dir: Path

    @classmethod
    def from_file(cls, manifest_path: Path) -> "SkillManifest":
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ManifestError(f"Manifest must be a JSON object: {manifest_path}")

        for req_field in ("id", "name", "version", "description", "permissions", "commands", "entrypoint"):
            if req_field not in data:
                raise ManifestError(f"Manifest missing required field '{req_field}': {manifest_path}")

        skill_id = str(data["id"]).strip()
        if not skill_id or not all(c.isalnum() or c in {"_", "-"} for c in skill_id):
            raise ManifestError(f"Invalid skill id '{skill_id}' in {manifest_path}")

        perms = data["permissions"]
        if not isinstance(perms, list):
            raise ManifestError(f"'permissions' must be a list in {manifest_path}")
        clean_perms: list[str] = []
        for p in perms:
            ps = str(p).strip()
            if ps not in ALLOWED_PERMISSIONS:
                raise ManifestError(f"Disallowed permission '{ps}' in {manifest_path}")
            if ps not in clean_perms:
                clean_perms.append(ps)

        cmds = data["commands"]
        if not isinstance(cmds, list) or not cmds:
            raise ManifestError(f"'commands' must be a non-empty list in {manifest_path}")
        for cmd in cmds:
            if not isinstance(cmd, dict) or not cmd.get("intent"):
                raise ManifestError(f"Each command entry requires an 'intent' in {manifest_path}")

        entry = str(data["entrypoint"]).strip()
        skill_dir = manifest_path.parent.resolve()
        entry_path = (skill_dir / entry).resolve()
        try:
            entry_path.relative_to(skill_dir)
        except ValueError as exc:
            raise ManifestError(f"Entrypoint escapes skill directory: {entry}") from exc
        if not entry_path.is_file():
            raise ManifestError(f"Entrypoint file not found: {entry_path}")

        return cls(
            id=skill_id,
            name=str(data["name"]),
            version=str(data["version"]),
            description=str(data["description"]),
            permissions=clean_perms,
            commands=cmds,
            entrypoint=entry,
            skill_dir=skill_dir,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "permissions": list(self.permissions),
            "commands": list(self.commands),
            "entrypoint": self.entrypoint,
            "skill_dir": str(self.skill_dir),
        }


class SkillContext:
    """Capability-guarded runtime context passed to skill handlers."""

    def __init__(
        self,
        skill_id: str,
        granted_permissions: list[str],
        vault_dir: Path | None = None,
        notifier: Callable[[str, str], None] | None = None,
        clipboard_reader: Callable[[], str] | None = None,
    ) -> None:
        self.skill_id = skill_id
        self.granted_permissions = frozenset(granted_permissions)
        self._vault_dir = vault_dir.resolve() if vault_dir else None
        self._notifier = notifier
        self._clipboard_reader = clipboard_reader

    def require(self, permission: str) -> None:
        if permission not in ALLOWED_PERMISSIONS:
            raise SkillPermissionError(f"Unknown capability '{permission}'")
        if permission not in self.granted_permissions:
            raise SkillPermissionError(
                f"Skill '{self.skill_id}' denied capability '{permission}' (not declared in manifest)"
            )

    def read_vault_file(self, rel_path: str) -> str:
        self.require("fs.vault_read")
        if self._vault_dir is None:
            raise RuntimeError("Vault directory not configured")
        target = (self._vault_dir / rel_path).resolve()
        target.relative_to(self._vault_dir)
        return target.read_text(encoding="utf-8", errors="replace")

    def write_vault_file(self, rel_path: str, content: str) -> Path:
        self.require("fs.vault_write")
        if self._vault_dir is None:
            raise RuntimeError("Vault directory not configured")
        target = (self._vault_dir / rel_path).resolve()
        target.relative_to(self._vault_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def read_clipboard(self) -> str:
        self.require("os.clipboard_read")
        if self._clipboard_reader is not None:
            return self._clipboard_reader()
        return ""

    def notify(self, title: str, message: str) -> None:
        self.require("os.notify")
        if self._notifier is not None:
            self._notifier(title, message)


class PluginManager:
    """Discovers skills/*/manifest.json, persists state in skill_registry, and runs skills safely."""

    def __init__(
        self,
        skills_dir: Path,
        db_path: Path,
        vault_dir: Path | None = None,
    ) -> None:
        self.skills_dir = skills_dir.resolve()
        self.db_path = db_path
        self.vault_dir = vault_dir
        init_jarvis_db(self.db_path)
        self._manifests: dict[str, SkillManifest] = {}
        self._errors: dict[str, str] = {}

    def discover(self) -> dict[str, Any]:
        self._manifests.clear()
        self._errors.clear()
        if not self.skills_dir.is_dir():
            return {"discovered": [], "errors": {}}

        conn = connect_jarvis_db(self.db_path)
        try:
            for manifest_path in sorted(self.skills_dir.glob("*/manifest.json")):
                try:
                    manifest = SkillManifest.from_file(manifest_path)
                except Exception as exc:  # noqa: BLE001
                    self._errors[str(manifest_path)] = str(exc)
                    continue

                self._manifests[manifest.id] = manifest
                existing = conn.execute(
                    "SELECT enabled FROM skill_registry WHERE skill_id = ?", (manifest.id,)
                ).fetchone()
                enabled = int(existing["enabled"]) if existing is not None else 1
                conn.execute(
                    """
                    INSERT INTO skill_registry (skill_id, manifest_json, permissions_json, enabled, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(skill_id) DO UPDATE SET
                        manifest_json = excluded.manifest_json,
                        permissions_json = excluded.permissions_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        manifest.id,
                        json.dumps(manifest.to_dict()),
                        json.dumps(manifest.permissions),
                        enabled,
                        utc_now_iso(),
                    ),
                )
            conn.commit()
        finally:
            conn.close()

        return {
            "discovered": [m.to_dict() for m in self._manifests.values()],
            "errors": dict(self._errors),
        }

    def list_skills(self) -> list[dict[str, Any]]:
        if not self._manifests:
            self.discover()
        conn = connect_jarvis_db(self.db_path)
        try:
            rows = conn.execute("SELECT * FROM skill_registry ORDER BY skill_id ASC").fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                out.append(
                    {
                        "skill_id": str(r["skill_id"]),
                        "manifest": json.loads(r["manifest_json"]),
                        "permissions": json.loads(r["permissions_json"]),
                        "enabled": bool(r["enabled"]),
                        "updated_at": str(r["updated_at"]),
                    }
                )
            return out
        finally:
            conn.close()

    def set_enabled(self, skill_id: str, enabled: bool) -> dict[str, Any]:
        conn = connect_jarvis_db(self.db_path)
        try:
            cur = conn.execute(
                "UPDATE skill_registry SET enabled = ?, updated_at = ? WHERE skill_id = ?",
                (1 if enabled else 0, utc_now_iso(), skill_id),
            )
            conn.commit()
            if cur.rowcount == 0:
                raise ValueError(f"Skill '{skill_id}' not found in registry")
            row = conn.execute("SELECT * FROM skill_registry WHERE skill_id = ?", (skill_id,)).fetchone()
            return {
                "skill_id": str(row["skill_id"]),
                "enabled": bool(row["enabled"]),
                "updated_at": str(row["updated_at"]),
            }
        finally:
            conn.close()

    def execute(
        self,
        skill_id: str,
        intent: str,
        params: dict[str, Any] | None = None,
        required_permission: str | None = None,
        context: SkillContext | None = None,
    ) -> dict[str, Any]:
        if skill_id not in self._manifests:
            self.discover()
        manifest = self._manifests.get(skill_id)
        if manifest is None:
            raise ValueError(f"Skill '{skill_id}' not found")

        conn = connect_jarvis_db(self.db_path)
        try:
            row = conn.execute(
                "SELECT enabled, permissions_json FROM skill_registry WHERE skill_id = ?",
                (skill_id,),
            ).fetchone()
        finally:
            conn.close()

        if row is not None and not bool(row["enabled"]):
            raise SkillPermissionError(f"Skill '{skill_id}' is disabled")

        granted = json.loads(row["permissions_json"]) if row is not None else manifest.permissions
        ctx = context or SkillContext(
            skill_id=skill_id,
            granted_permissions=granted,
            vault_dir=self.vault_dir,
        )

        if required_permission:
            ctx.require(required_permission)

        entry_path = (manifest.skill_dir / manifest.entrypoint).resolve()
        spec = importlib.util.spec_from_file_location(f"jarvis_skill_{manifest.id}", str(entry_path))
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Unable to load skill module: {entry_path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        handler = getattr(mod, "handle", None)
        if not callable(handler):
            raise RuntimeError(f"Skill '{skill_id}' entrypoint missing callable handle(intent, params, ctx)")

        result = handler(intent, dict(params or {}), ctx)
        return {
            "skill_id": skill_id,
            "intent": intent,
            "result": result,
        }
