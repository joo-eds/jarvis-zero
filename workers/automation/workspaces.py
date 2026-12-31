"""Named workspace snapshot capture & restore (apps + URLs) backed by workspace_snapshots."""

from __future__ import annotations

import json
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import psutil

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso


def capture_live_windows() -> tuple[list[dict[str, str]], list[str]]:
    """Capture visible foreground desktop applications (name, exe_path, title) safely."""
    apps: list[dict[str, str]] = []
    seen_exes: set[str] = set()

    if sys.platform == "win32":
        try:
            import win32gui  # type: ignore[import-not-found]
            import win32process  # type: ignore[import-not-found]

            def _enum_cb(hwnd: int, _extra: Any) -> bool:
                if not win32gui.IsWindowVisible(hwnd):
                    return True
                title = (win32gui.GetWindowText(hwnd) or "").strip()
                if not title:
                    return True
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                if not pid:
                    return True
                try:
                    proc = psutil.Process(pid)
                    exe = proc.exe()
                    name = proc.name()
                except Exception:
                    return True
                key = exe.lower()
                if key not in seen_exes:
                    seen_exes.add(key)
                    apps.append({"name": name, "path": exe, "title": title})
                return True

            win32gui.EnumWindows(_enum_cb, None)
        except Exception:
            pass

    return apps[:25], []


def _is_safe_http_url(url: str) -> bool:
    try:
        parsed = urlparse(url.strip())
        return parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)
    except Exception:
        return False


class WorkspaceManager:
    """Captures and restores named workspace snapshots in JARVIS DB."""

    def __init__(
        self,
        db_path: Path,
        app_launcher: Callable[[dict[str, Any]], bool] | None = None,
        url_opener: Callable[[str], bool] | None = None,
    ) -> None:
        self.db_path = db_path
        self._app_launcher = app_launcher
        self._url_opener = url_opener
        init_jarvis_db(self.db_path)

    def capture(
        self,
        name: str,
        apps: list[dict[str, Any] | str] | None = None,
        urls: list[str] | None = None,
    ) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Workspace name cannot be empty")

        if apps is None and urls is None:
            live_apps, live_urls = capture_live_windows()
            apps_norm = live_apps
            urls_norm = live_urls
        else:
            apps_norm = []
            for a in apps or []:
                if isinstance(a, str):
                    apps_norm.append({"name": Path(a).name, "path": a})
                elif isinstance(a, dict):
                    apps_norm.append(a)
            urls_norm = [u.strip() for u in (urls or []) if _is_safe_http_url(str(u))]

        now = utc_now_iso()
        conn = connect_jarvis_db(self.db_path)
        try:
            conn.execute(
                """
                INSERT INTO workspace_snapshots (name, apps_json, urls_json, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    apps_json = excluded.apps_json,
                    urls_json = excluded.urls_json,
                    created_at = excluded.created_at
                """,
                (clean_name, json.dumps(apps_norm), json.dumps(urls_norm), now),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM workspace_snapshots WHERE name = ?", (clean_name,)
            ).fetchone()
            return self._row_to_dict(row)
        finally:
            conn.close()

    def list_snapshots(self) -> list[dict[str, Any]]:
        conn = connect_jarvis_db(self.db_path)
        try:
            rows = conn.execute("SELECT * FROM workspace_snapshots ORDER BY id DESC").fetchall()
            return [self._row_to_dict(r) for r in rows]
        finally:
            conn.close()

    def delete_snapshot(self, name: str) -> bool:
        conn = connect_jarvis_db(self.db_path)
        try:
            cur = conn.execute("DELETE FROM workspace_snapshots WHERE name = ?", (name.strip(),))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def restore(self, name: str, dry_run: bool = False) -> dict[str, Any]:
        conn = connect_jarvis_db(self.db_path)
        try:
            row = conn.execute(
                "SELECT * FROM workspace_snapshots WHERE name = ?", (name.strip(),)
            ).fetchone()
        finally:
            conn.close()

        if row is None:
            raise ValueError(f"Workspace '{name}' not found")

        snap = self._row_to_dict(row)
        launched_apps: list[str] = []
        opened_urls: list[str] = []
        errors: list[str] = []

        for app in snap["apps"]:
            target = str(app.get("path") or app.get("name") or "").strip()
            if not target:
                continue
            if dry_run:
                launched_apps.append(target)
                continue
            try:
                if self._app_launcher is not None:
                    if self._app_launcher(app):
                        launched_apps.append(target)
                else:
                    if Path(target).exists():
                        subprocess.Popen([target], shell=False)
                        launched_apps.append(target)
                    else:
                        errors.append(f"Executable not found: {target}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"Failed to launch {target}: {exc}")

        for url in snap["urls"]:
            if not _is_safe_http_url(url):
                errors.append(f"Blocked unsafe URL: {url}")
                continue
            if dry_run:
                opened_urls.append(url)
                continue
            try:
                if self._url_opener is not None:
                    if self._url_opener(url):
                        opened_urls.append(url)
                else:
                    webbrowser.open(url, new=2)
                    opened_urls.append(url)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"Failed to open {url}: {exc}")

        return {
            "restored": True,
            "name": snap["name"],
            "dry_run": dry_run,
            "launched_apps": launched_apps,
            "opened_urls": opened_urls,
            "errors": errors,
        }

    @staticmethod
    def _row_to_dict(row: Any) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "apps": json.loads(row["apps_json"]),
            "urls": json.loads(row["urls_json"]),
            "created_at": str(row["created_at"]),
        }
