"""Phase 4 Windows OS controls, Start Menu alias indexer, pycaw volume, timers, and psutil telemetry."""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

import psutil

from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso


def _is_headless(override: bool | None) -> bool:
    if override is not None:
        return override
    return (
        os.environ.get("JARVIS_WIN_HEADLESS", "0") == "1"
        or os.environ.get("JARVIS_PRODUCTIVITY_HEADLESS", "0") == "1"
    )


WEB_SERVICE_URLS: dict[str, str] = {
    "google": "https://www.google.com",
    "youtube": "https://www.youtube.com",
    "spotify": "https://open.spotify.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
    "mail": "https://mail.google.com",
    "google drive": "https://drive.google.com",
    "gdrive": "https://drive.google.com",
    "drive": "https://drive.google.com",
    "google calendar": "https://calendar.google.com",
    "calendar": "https://calendar.google.com",
    "gcal": "https://calendar.google.com",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "whatsapp web": "https://web.whatsapp.com",
    "whatsapp": "https://web.whatsapp.com",
    "notion": "https://www.notion.so",
    "figma": "https://www.figma.com",
    "canva": "https://www.canva.com",
    "instagram": "https://www.instagram.com",
    "tiktok": "https://www.tiktok.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "reddit": "https://www.reddit.com",
    "linkedin": "https://www.linkedin.com",
    "netflix": "https://www.netflix.com",
    "tokopedia": "https://www.tokopedia.com",
    "shopee": "https://shopee.co.id",
    "wikipedia": "https://id.wikipedia.org",
    "translate": "https://translate.google.com",
    "google translate": "https://translate.google.com",
}


class WinControlsManager:
    """Windows OS controls, app alias CRUD, timers/stopwatches, and process management."""

    def __init__(
        self,
        db_path: Path,
        *,
        start_menu_dirs: list[Path] | None = None,
        headless: bool | None = None,
        notify_fn: Callable[[str, dict[str, Any]], None] | None = None,
        process_spawner: Callable[[list[str]], int] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        init_jarvis_db(self.db_path)
        self.headless = _is_headless(headless)
        self.notify_fn = notify_fn
        self.process_spawner = process_spawner
        self._start_menu_dirs = start_menu_dirs

        self._lock = threading.RLock()
        self._sim_volume: int = 60
        self._sim_muted: bool = False
        self._sim_brightness: int = 75
        self._sim_wifi: bool = True
        self._sim_bluetooth: bool = True

        self._next_timer_id = 1
        self._timers: dict[int, dict[str, Any]] = {}
        self._timer_handles: dict[int, threading.Timer] = {}

        self._next_sw_id = 1
        self._stopwatches: dict[int, dict[str, Any]] = {}
        self._indexed_once = False

    def stop(self) -> None:
        with self._lock:
            for handle in self._timer_handles.values():
                handle.cancel()
            self._timer_handles.clear()

    # ------------------------------------------------------------------
    # Start Menu App Indexer & Custom Alias CRUD
    # ------------------------------------------------------------------

    def _default_start_menu_dirs(self) -> list[Path]:
        if self._start_menu_dirs is not None:
            return list(self._start_menu_dirs)
        dirs: list[Path] = []
        if sys.platform == "win32":
            prog_data = os.environ.get("ProgramData")
            app_data = os.environ.get("APPDATA")
            if prog_data:
                dirs.append(Path(prog_data) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
            if app_data:
                dirs.append(Path(app_data) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
        return [d for d in dirs if d.is_dir()]

    def _resolve_lnk_target(self, lnk_path: Path) -> str:
        if sys.platform == "win32" and not self.headless:
            try:
                import pythoncom  # type: ignore[import-not-found]
                import win32com.client  # type: ignore[import-not-found]

                pythoncom.CoInitialize()
                try:
                    shell = win32com.client.Dispatch("WScript.Shell")
                    shortcut = shell.CreateShortcut(str(lnk_path))
                    target = str(shortcut.TargetPath or "").strip()
                    if target:
                        return target
                finally:
                    pythoncom.CoUninitialize()
            except Exception:  # noqa: BLE001
                pass
        return str(lnk_path)

    def index_start_menu(self, dirs: list[Path] | None = None) -> dict[str, Any]:
        scan_dirs = dirs if dirs is not None else self._default_start_menu_dirs()
        discovered: list[tuple[str, str]] = []
        seen_aliases: set[str] = set()

        # Also include Desktop shortcuts and common Windows install paths for better discovery
        if sys.platform == "win32" and dirs is None and self._start_menu_dirs is None:
            user_profile = os.environ.get("USERPROFILE")
            if user_profile:
                desk = Path(user_profile) / "Desktop"
                if desk.is_dir():
                    scan_dirs.append(desk)
            common_apps = {
                "chrome": [
                    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                ],
                "edge": [
                    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                ],
                "firefox": [
                    r"C:\Program Files\Mozilla Firefox\firefox.exe",
                ],
                "notepad": [r"C:\Windows\System32\notepad.exe"],
                "explorer": [r"C:\Windows\explorer.exe"],
                "calc": [r"C:\Windows\System32\calc.exe"],
                "taskmgr": [r"C:\Windows\System32\Taskmgr.exe"],
            }
            local_app = os.environ.get("LOCALAPPDATA")
            if local_app:
                common_apps["vscode"] = [str(Path(local_app) / "Programs" / "Microsoft VS Code" / "Code.exe")]
                common_apps["cursor"] = [str(Path(local_app) / "Programs" / "cursor" / "Cursor.exe")]
                common_apps["spotify"] = [str(Path(os.environ.get("APPDATA", "")) / "Spotify" / "Spotify.exe")]
                common_apps["discord"] = [str(Path(local_app) / "Discord" / "Update.exe")]
            for alias, cands in common_apps.items():
                if alias not in seen_aliases:
                    for c in cands:
                        if Path(c).is_file():
                            seen_aliases.add(alias)
                            discovered.append((alias, c))
                            break

        for root_dir in scan_dirs:
            if not root_dir.is_dir():
                continue
            for item in sorted(root_dir.rglob("*")):
                if not item.is_file():
                    continue
                suffix = item.suffix.lower()
                if suffix not in (".lnk", ".exe"):
                    continue
                alias = item.stem.strip().lower()
                if not alias or alias in seen_aliases:
                    continue
                if any(skip in alias for skip in ("uninstall", "readme", "help", "license")):
                    continue
                target = self._resolve_lnk_target(item) if suffix == ".lnk" else str(item)
                seen_aliases.add(alias)
                discovered.append((alias, target))

        now = utc_now_iso()
        conn = connect_jarvis_db(self.db_path)
        try:
            for alias, exe_path in discovered:
                conn.execute(
                    """
                    INSERT INTO app_aliases (alias, executable_path, source, updated_at)
                    VALUES (?, ?, 'start_menu', ?)
                    ON CONFLICT(alias) DO UPDATE SET
                        executable_path = CASE
                            WHEN app_aliases.source = 'custom' THEN app_aliases.executable_path
                            ELSE excluded.executable_path
                        END,
                        updated_at = excluded.updated_at
                    """,
                    (alias, exe_path, now),
                )
            conn.commit()
        finally:
            conn.close()

        return {"indexed": len(discovered), "aliases": [a for a, _ in discovered]}

    def add_alias(self, alias: str, executable_path: str) -> dict[str, Any]:
        clean_alias = (alias or "").strip().lower()
        clean_path = (executable_path or "").strip()
        if not clean_alias or not clean_path:
            raise ValueError("alias and executable_path must not be empty")
        now = utc_now_iso()
        conn = connect_jarvis_db(self.db_path)
        try:
            conn.execute(
                """
                INSERT INTO app_aliases (alias, executable_path, source, updated_at)
                VALUES (?, ?, 'custom', ?)
                ON CONFLICT(alias) DO UPDATE SET
                    executable_path = excluded.executable_path,
                    source = 'custom',
                    updated_at = excluded.updated_at
                """,
                (clean_alias, clean_path, now),
            )
            conn.commit()
            row = conn.execute(
                "SELECT id, alias, executable_path, source, updated_at FROM app_aliases WHERE alias = ?",
                (clean_alias,),
            ).fetchone()
            return dict(row) if row else {}
        finally:
            conn.close()

    def list_aliases(self, query: str | None = None) -> list[dict[str, Any]]:
        conn = connect_jarvis_db(self.db_path)
        try:
            if query and query.strip():
                like = f"%{query.strip().lower()}%"
                rows = conn.execute(
                    "SELECT id, alias, executable_path, source, updated_at FROM app_aliases "
                    "WHERE lower(alias) LIKE ? ORDER BY alias ASC",
                    (like,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, alias, executable_path, source, updated_at FROM app_aliases ORDER BY alias ASC"
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def remove_alias(self, alias: str) -> dict[str, Any]:
        clean = (alias or "").strip().lower()
        if not clean:
            raise ValueError("alias must not be empty")
        conn = connect_jarvis_db(self.db_path)
        try:
            cur = conn.execute("DELETE FROM app_aliases WHERE lower(alias) = ?", (clean,))
            conn.commit()
            return {"removed": cur.rowcount > 0, "alias": clean}
        finally:
            conn.close()

    def resolve_app(self, target: str) -> str | None:
        clean = (target or "").strip()
        if not clean:
            return None
        low = clean.lower()

        # Built-in Windows URI / shell commands
        builtin_uris = {
            "ms-settings:": "ms-settings:",
            "settings": "ms-settings:",
            "whatsapp": "whatsapp:",
        }
        if low in builtin_uris:
            return builtin_uris[low]

        # Exact alias lookup
        if not self._indexed_once and self._start_menu_dirs is None and not self.headless:
            self._indexed_once = True
            try:
                conn_check = connect_jarvis_db(self.db_path)
                try:
                    cnt = int(conn_check.execute("SELECT COUNT(*) FROM app_aliases").fetchone()[0])
                finally:
                    conn_check.close()
                if cnt == 0:
                    self.index_start_menu()
            except Exception:  # noqa: BLE001
                pass

        conn = connect_jarvis_db(self.db_path)
        try:
            row = conn.execute(
                "SELECT executable_path FROM app_aliases WHERE lower(alias) = ?",
                (low,),
            ).fetchone()
            if row:
                return str(row["executable_path"])

            # Fuzzy / substring lookup against indexed Start Menu & custom aliases
            rows = conn.execute("SELECT alias, executable_path FROM app_aliases").fetchall()
            best_score = 0.0
            best_path: str | None = None
            from difflib import SequenceMatcher

            for r in rows:
                alias_str = str(r["alias"]).lower()
                if low in alias_str or alias_str in low:
                    score = 0.88 + 0.1 * (min(len(low), len(alias_str)) / max(1, max(len(low), len(alias_str))))
                else:
                    score = SequenceMatcher(None, low, alias_str).ratio()
                if score > best_score:
                    best_score = score
                    best_path = str(r["executable_path"])
            if best_score >= 0.72 and best_path:
                return best_path
        finally:
            conn.close()

        # Fallback executable name mapping
        fallback_bins = {
            "vscode": "code",
            "vs code": "code",
            "chrome": "chrome",
            "edge": "msedge",
            "kalkulator": "calc",
            "calculator": "calc",
            "terminal": "wt",
            "explorer": "explorer",
            "notepad": "notepad",
            "task manager": "taskmgr",
        }
        mapped = fallback_bins.get(low, clean)
        candidate = Path(mapped)
        if candidate.is_file():
            return str(candidate)
        found = shutil.which(mapped)
        if found:
            return found
        # Windows Registry App Paths fallback (finds Chrome/Firefox/Word/Excel reliably!)
        if sys.platform == "win32" and not self.headless:
            try:
                import winreg

                exe_name = mapped if mapped.lower().endswith(".exe") else f"{mapped}.exe"
                for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                    try:
                        with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}") as k:
                            val, _ = winreg.QueryValueEx(k, None)
                            if val and Path(val).is_file():
                                return str(val)
                    except OSError:
                        continue
            except Exception:  # noqa: BLE001
                pass

        # On real Windows non-headless, allow launching standard known binaries/apps by name
        if sys.platform == "win32" and not self.headless and low in fallback_bins:
            return mapped
        return None

    def open_url(self, url: str, browser: str | None = None) -> dict[str, Any]:
        raw = (url or "").strip()
        if not raw:
            raise ValueError("URL atau nama situs kosong.")
        low = raw.lower()
        if low in WEB_SERVICE_URLS:
            final_url = WEB_SERVICE_URLS[low]
        elif raw.startswith(("http://", "https://")):
            final_url = raw
        elif "." in raw and " " not in raw:
            final_url = f"https://{raw}"
        else:
            final_url = f"https://www.google.com/search?q={raw.replace(' ', '+')}"

        if self.headless:
            return {"opened": True, "url": final_url, "browser": browser or "default", "simulated": True}

        if browser:
            b_exe = self.resolve_app(browser)
            if b_exe:
                if self.process_spawner is not None:
                    self.process_spawner([b_exe, final_url])
                else:
                    subprocess.Popen([b_exe, final_url], shell=False)  # noqa: S603
                return {"opened": True, "url": final_url, "browser": browser, "simulated": False}

        if sys.platform == "win32":
            os.startfile(final_url)  # noqa: S606
            return {"opened": True, "url": final_url, "browser": browser or "default", "simulated": False}
        import webbrowser

        webbrowser.open(final_url)
        return {"opened": True, "url": final_url, "browser": browser or "default", "simulated": False}

    def open_folder(self, target: str, vault_dir: Path | None = None) -> dict[str, Any]:
        """Open common Windows user folders (Downloads, Documents, Desktop, Pictures, Videos, Music, Vault)."""
        raw = (target or "").strip().lower()
        home = Path.home()
        folder_map: dict[str, Path] = {
            "downloads": home / "Downloads",
            "download": home / "Downloads",
            "unduhan": home / "Downloads",
            "documents": home / "Documents",
            "document": home / "Documents",
            "dokumen": home / "Documents",
            "desktop": home / "Desktop",
            "pictures": home / "Pictures",
            "picture": home / "Pictures",
            "gambar": home / "Pictures",
            "foto": home / "Pictures",
            "videos": home / "Videos",
            "video": home / "Videos",
            "music": home / "Music",
            "musik": home / "Music",
            "home": home,
            "user": home,
            "vault": Path(vault_dir) if vault_dir is not None else (self.db_path.parent.parent / "Vault"),
        }
        resolved = folder_map.get(raw)
        if resolved is None:
            candidate = Path(target)
            if candidate.exists() and candidate.is_dir():
                resolved = candidate
            else:
                resolved = home / "Downloads"
                raw = raw or "downloads"
        label = raw.title() if raw else resolved.name
        if self.headless:
            return {"opened": True, "folder": label, "path": str(resolved), "simulated": True}
        try:
            resolved.mkdir(parents=True, exist_ok=True)
            if sys.platform == "win32":
                os.startfile(str(resolved))  # noqa: S606
            else:
                subprocess.Popen(["xdg-open", str(resolved)], shell=False)  # noqa: S603
            return {"opened": True, "folder": label, "path": str(resolved), "simulated": False}
        except Exception as exc:  # noqa: BLE001
            return {"opened": False, "folder": label, "path": str(resolved), "error": str(exc), "simulated": False}

    def launch_app(self, target: str, args: list[str] | None = None) -> dict[str, Any]:
        resolved = self.resolve_app(target)
        if not resolved:
            low_target = (target or "").strip().lower()
            if low_target in WEB_SERVICE_URLS:
                web_res = self.open_url(WEB_SERVICE_URLS[low_target])
                return {
                    "launched": True,
                    "opened_web_fallback": True,
                    "target": target,
                    "url": web_res["url"],
                    "simulated": web_res["simulated"],
                }
            if self.headless:
                known_headless = {
                    "chrome", "msedge", "edge", "firefox", "code", "vscode", "cursor",
                    "notepad", "explorer", "wt", "terminal", "powershell", "cmd",
                    "spotify", "discord", "whatsapp", "telegram", "winword", "excel",
                    "powerpnt", "calc", "mspaint", "taskmgr",
                }
                if low_target in known_headless:
                    return {
                        "launched": True,
                        "target": target,
                        "executable_path": low_target,
                        "pid": 0,
                        "simulated": True,
                    }
            raise FileNotFoundError(f"Aplikasi '{target}' belum ditemukan di komputer ini.")
        safe_args = [str(a) for a in (args or [])]
        cmd = [resolved, *safe_args]

        if self.process_spawner is not None:
            pid = int(self.process_spawner(cmd))
            return {"launched": True, "target": target, "executable_path": resolved, "pid": pid, "simulated": True}

        if self.headless:
            return {"launched": True, "target": target, "executable_path": resolved, "pid": 0, "simulated": True}

        if sys.platform == "win32" and (resolved.lower().endswith(".lnk") or resolved.endswith(":")) and not safe_args:
            os.startfile(resolved)  # noqa: S606
            return {"launched": True, "target": target, "executable_path": resolved, "pid": None, "simulated": False}

        proc = subprocess.Popen(cmd, shell=False)  # noqa: S603
        return {"launched": True, "target": target, "executable_path": resolved, "pid": proc.pid, "simulated": False}

    def close_app(self, target: str, *, confirmed: bool = True) -> dict[str, Any]:
        clean = (target or "").strip().lower()
        if not clean:
            raise ValueError("Nama aplikasi kosong.")
        if not confirmed:
            return {"ok": False, "needs_confirm": True, "target": target}
        if self.headless:
            return {"ok": True, "target": target, "closed_count": 1, "simulated": True}

        closed = 0
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                pname = str(proc.info.get("name") or "").lower()
                if clean in pname and int(proc.info["pid"]) != os.getpid():
                    proc.terminate()
                    closed += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return {"ok": closed > 0, "target": target, "closed_count": closed, "simulated": False}

    def adjust_volume(self, delta: int) -> dict[str, Any]:
        cur = int(self.get_volume().get("volume_percent", 50))
        return self.set_volume(max(0, min(100, cur + int(delta))))

    def adjust_brightness(self, delta: int) -> dict[str, Any]:
        cur = int(self.get_brightness().get("brightness_percent", 75))
        return self.set_brightness(max(5, min(100, cur + int(delta))))

    def control_media(self, action: str) -> dict[str, Any]:
        act = (action or "play_pause").strip().lower()
        vk_map = {
            "play_pause": 0xB3,  # VK_MEDIA_PLAY_PAUSE
            "pause": 0xB3,
            "play": 0xB3,
            "next": 0xB0,        # VK_MEDIA_NEXT_TRACK
            "prev": 0xB1,        # VK_MEDIA_PREV_TRACK
        }
        vk = vk_map.get(act, 0xB3)
        if sys.platform == "win32" and not self.headless:
            try:
                user32 = ctypes.windll.user32
                user32.keybd_event(vk, 0, 0, 0)
                user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP
                return {"ok": True, "media_action": act, "simulated": False}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "media_action": act, "error": str(exc), "simulated": False}
        return {"ok": True, "media_action": act, "simulated": True}

    def control_window(self, action: str, prev_hwnd: int = 0) -> dict[str, Any]:
        act = (action or "maximize").strip().lower()
        if sys.platform == "win32" and not self.headless:
            try:
                user32 = ctypes.windll.user32
                hwnd = int(prev_hwnd) if prev_hwnd else int(user32.GetForegroundWindow())
                if act == "minimize_all":
                    # Win + D
                    user32.keybd_event(0x5B, 0, 0, 0)
                    user32.keybd_event(0x44, 0, 0, 0)
                    user32.keybd_event(0x44, 0, 2, 0)
                    user32.keybd_event(0x5B, 0, 2, 0)
                    return {"ok": True, "window_action": act, "simulated": False}
                if act == "snap_left" and hwnd:
                    user32.SetForegroundWindow(hwnd)
                    user32.keybd_event(0x5B, 0, 0, 0)
                    user32.keybd_event(0x25, 0, 0, 0)
                    user32.keybd_event(0x25, 0, 2, 0)
                    user32.keybd_event(0x5B, 0, 2, 0)
                    return {"ok": True, "window_action": act, "simulated": False}
                if act == "snap_right" and hwnd:
                    user32.SetForegroundWindow(hwnd)
                    user32.keybd_event(0x5B, 0, 0, 0)
                    user32.keybd_event(0x27, 0, 0, 0)
                    user32.keybd_event(0x27, 0, 2, 0)
                    user32.keybd_event(0x5B, 0, 2, 0)
                    return {"ok": True, "window_action": act, "simulated": False}
                if act == "maximize" and hwnd:
                    user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
                    return {"ok": True, "window_action": act, "simulated": False}
                if act == "close_active" and hwnd:
                    user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
                    return {"ok": True, "window_action": act, "simulated": False}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "window_action": act, "error": str(exc), "simulated": False}
        return {"ok": True, "window_action": act, "prev_hwnd": int(prev_hwnd), "simulated": True}

    # ------------------------------------------------------------------
    # Audio Volume & Mute (pycaw with safe fallback)
    # ------------------------------------------------------------------

    def _with_pycaw_endpoint(self, fn: Callable[[Any], Any]) -> Any:
        import comtypes  # type: ignore[import-not-found]
        from pycaw.pycaw import AudioUtilities  # type: ignore[import-not-found]

        comtypes.CoInitialize()
        try:
            device = AudioUtilities.GetSpeakers()
            if hasattr(device, "EndpointVolume"):
                endpoint = device.EndpointVolume
            else:
                from ctypes import POINTER, cast
                from comtypes import CLSCTX_ALL
                from pycaw.pycaw import IAudioEndpointVolume

                iface = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                endpoint = cast(iface, POINTER(IAudioEndpointVolume))
            return fn(endpoint)
        finally:
            comtypes.CoUninitialize()

    def get_volume(self) -> dict[str, Any]:
        if sys.platform == "win32" and not self.headless:
            try:
                vol, muted = self._with_pycaw_endpoint(
                    lambda ep: (int(round(float(ep.GetMasterVolumeLevelScalar()) * 100.0)), bool(ep.GetMute()))
                )
                return {"volume_percent": vol, "muted": muted, "simulated": False}
            except Exception:  # noqa: BLE001
                pass
        with self._lock:
            return {"volume_percent": self._sim_volume, "muted": self._sim_muted, "simulated": True}

    def set_volume(self, percent: int) -> dict[str, Any]:
        clamped = max(0, min(100, int(percent)))
        if sys.platform == "win32" and not self.headless:
            try:
                self._with_pycaw_endpoint(lambda ep: ep.SetMasterVolumeLevelScalar(clamped / 100.0, None))
                return {"volume_percent": clamped, "simulated": False}
            except Exception:  # noqa: BLE001
                pass
        with self._lock:
            self._sim_volume = clamped
            return {"volume_percent": self._sim_volume, "simulated": True}

    def set_mute(self, muted: bool) -> dict[str, Any]:
        flag = bool(muted)
        if sys.platform == "win32" and not self.headless:
            try:
                self._with_pycaw_endpoint(lambda ep: ep.SetMute(1 if flag else 0, None))
                return {"muted": flag, "simulated": False}
            except Exception:  # noqa: BLE001
                pass
        with self._lock:
            self._sim_muted = flag
            return {"muted": self._sim_muted, "simulated": True}

    # ------------------------------------------------------------------
    # Brightness (WMI) & Power / Radios
    # ------------------------------------------------------------------

    def get_brightness(self) -> dict[str, Any]:
        if sys.platform == "win32" and not self.headless:
            try:
                res = subprocess.run(
                    [
                        "powershell",
                        "-NoProfile",
                        "-Command",
                        "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | Select-Object -First 1).CurrentBrightness",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                    shell=False,
                )
                out = res.stdout.strip()
                if res.returncode == 0 and out.isdigit():
                    return {"brightness_percent": int(out), "simulated": False}
            except Exception:  # noqa: BLE001
                pass
        with self._lock:
            return {"brightness_percent": self._sim_brightness, "simulated": True}

    def set_brightness(self, percent: int) -> dict[str, Any]:
        clamped = max(0, min(100, int(percent)))
        if sys.platform == "win32" and not self.headless:
            try:
                res = subprocess.run(
                    [
                        "powershell",
                        "-NoProfile",
                        "-Command",
                        f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | Select-Object -First 1).WmiSetBrightness(1, {clamped})",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                    shell=False,
                )
                if res.returncode == 0:
                    return {"brightness_percent": clamped, "simulated": False}
            except Exception:  # noqa: BLE001
                pass
        with self._lock:
            self._sim_brightness = clamped
            return {"brightness_percent": self._sim_brightness, "simulated": True}

    def lock_workstation(self, *, confirmed: bool = False) -> dict[str, Any]:
        if not confirmed:
            return {
                "ok": False,
                "needs_confirm": True,
                "action": "win.lock",
                "message": "Confirmation required to lock workstation",
            }
        if sys.platform == "win32" and not self.headless:
            user32 = ctypes.windll.user32
            user32.LockWorkStation.restype = ctypes.wintypes.BOOL
            ok = bool(user32.LockWorkStation())
            return {"ok": ok, "action": "win.lock", "simulated": False}
        return {"ok": True, "action": "win.lock", "simulated": True}

    def sleep_system(self, *, confirmed: bool = False) -> dict[str, Any]:
        if not confirmed:
            return {
                "ok": False,
                "needs_confirm": True,
                "action": "win.sleep",
                "message": "Confirmation required to put PC to sleep",
            }
        if sys.platform == "win32" and not self.headless:
            powrprof = ctypes.windll.powrprof
            powrprof.SetSuspendState.argtypes = [
                ctypes.wintypes.BOOLEAN,
                ctypes.wintypes.BOOLEAN,
                ctypes.wintypes.BOOLEAN,
            ]
            powrprof.SetSuspendState.restype = ctypes.wintypes.BOOLEAN
            ok = bool(powrprof.SetSuspendState(0, 1, 0))
            return {"ok": ok, "action": "win.sleep", "simulated": False}
        return {"ok": True, "action": "win.sleep", "simulated": True}

    def toggle_wifi(self, enabled: bool, *, interface_name: str = "Wi-Fi") -> dict[str, Any]:
        state_str = "enabled" if enabled else "disabled"
        if sys.platform == "win32" and not self.headless:
            res = subprocess.run(
                ["netsh", "interface", "set", "interface", f"name={interface_name}", f"admin={state_str}"],
                capture_output=True,
                text=True,
                timeout=5.0,
                shell=False,
            )
            return {
                "ok": res.returncode == 0,
                "wifi_enabled": bool(enabled),
                "interface": interface_name,
                "error": res.stderr.strip() or res.stdout.strip() if res.returncode != 0 else None,
                "simulated": False,
            }
        with self._lock:
            self._sim_wifi = bool(enabled)
            return {"ok": True, "wifi_enabled": self._sim_wifi, "interface": interface_name, "simulated": True}

    def toggle_bluetooth(self, enabled: bool) -> dict[str, Any]:
        target_state = "On" if enabled else "Off"
        if sys.platform == "win32" and not self.headless:
            import base64

            ps_script = (
                "$ErrorActionPreference = 'Stop'\n"
                "Add-Type -AssemblyName System.Runtime.WindowsRuntime\n"
                "[void][Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime]\n"
                "[void][Windows.Devices.Radios.RadioState,Windows.System.Devices,ContentType=WindowsRuntime]\n"
                "[void][Windows.Devices.Radios.RadioAccessStatus,Windows.System.Devices,ContentType=WindowsRuntime]\n"
                "$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { "
                "$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and "
                "$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]\n"
                "$accessOp = [Windows.Devices.Radios.Radio]::RequestAccessAsync()\n"
                "$accessTask = $asTaskGeneric.MakeGenericMethod("
                "[Windows.Devices.Radios.RadioAccessStatus]).Invoke($null, @($accessOp))\n"
                "if (-not $accessTask.Wait(4000)) { throw 'RequestAccessAsync timed out' }\n"
                "if ($accessTask.Result -ne [Windows.Devices.Radios.RadioAccessStatus]::Allowed) { "
                "throw ('Radio access denied: ' + $accessTask.Result) }\n"
                "$radiosOp = [Windows.Devices.Radios.Radio]::GetRadiosAsync()\n"
                "$radiosTask = $asTaskGeneric.MakeGenericMethod("
                "[System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]]).Invoke($null, @($radiosOp))\n"
                "if (-not $radiosTask.Wait(4000)) { throw 'GetRadiosAsync timed out' }\n"
                "$bt = @($radiosTask.Result | Where-Object { $_.Kind -eq 'Bluetooth' })\n"
                "if ($bt.Count -eq 0) { throw 'No Bluetooth radio found' }\n"
                f"$target = [Windows.Devices.Radios.RadioState]::'{target_state}'\n"
                "foreach ($r in $bt) {\n"
                "  $setOp = $r.SetStateAsync($target)\n"
                "  $setTask = $asTaskGeneric.MakeGenericMethod("
                "[Windows.Devices.Radios.RadioAccessStatus]).Invoke($null, @($setOp))\n"
                "  if (-not $setTask.Wait(4000)) { throw 'SetStateAsync timed out' }\n"
                "  if ($setTask.Result -ne [Windows.Devices.Radios.RadioAccessStatus]::Allowed) { "
                "throw ('SetStateAsync failed: ' + $setTask.Result) }\n"
                "}\n"
                "Write-Output 'ok'\n"
            )
            encoded = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
            try:
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-EncodedCommand", encoded],
                    capture_output=True,
                    text=True,
                    timeout=8.0,
                    shell=False,
                )
            except Exception as exc:  # noqa: BLE001
                return {
                    "ok": False,
                    "bluetooth_enabled": bool(enabled),
                    "simulated": False,
                    "error": str(exc),
                }
            if res.returncode == 0 and "ok" in res.stdout:
                return {"ok": True, "bluetooth_enabled": bool(enabled), "simulated": False}
            err_msg = (res.stderr or res.stdout or f"PowerShell exited with {res.returncode}").strip()
            return {
                "ok": False,
                "bluetooth_enabled": bool(enabled),
                "simulated": False,
                "error": err_msg,
            }
        with self._lock:
            self._sim_bluetooth = bool(enabled)
            return {"ok": True, "bluetooth_enabled": self._sim_bluetooth, "simulated": True}

    # ------------------------------------------------------------------
    # Timers & Stopwatches
    # ------------------------------------------------------------------

    def timer_start(self, *, label: str = "Timer", seconds: float = 60.0) -> dict[str, Any]:
        dur = max(0.05, float(seconds))
        with self._lock:
            tid = self._next_timer_id
            self._next_timer_id += 1
            now = time.monotonic()
            entry = {
                "id": tid,
                "label": (label or f"Timer {tid}").strip(),
                "duration_s": dur,
                "started_mono": now,
                "ends_mono": now + dur,
                "status": "running",
            }
            self._timers[tid] = entry

            def _on_expire() -> None:
                with self._lock:
                    t = self._timers.get(tid)
                    if t and t["status"] == "running":
                        t["status"] = "completed"
                        payload = {"id": tid, "label": t["label"], "duration_s": t["duration_s"]}
                    else:
                        payload = None
                    self._timer_handles.pop(tid, None)
                if payload and self.notify_fn is not None:
                    self.notify_fn("win.timer_done", payload)

            timer = threading.Timer(dur, _on_expire)
            timer.daemon = True
            self._timer_handles[tid] = timer
            timer.start()
            return self._snapshot_timer(entry)

    def _snapshot_timer(self, entry: dict[str, Any]) -> dict[str, Any]:
        remaining = max(0.0, entry["ends_mono"] - time.monotonic()) if entry["status"] == "running" else 0.0
        return {
            "id": entry["id"],
            "label": entry["label"],
            "duration_s": entry["duration_s"],
            "remaining_s": round(remaining, 3),
            "status": entry["status"],
        }

    def timer_status(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._snapshot_timer(t) for t in self._timers.values()]

    def timer_cancel(self, timer_id: int) -> dict[str, Any]:
        with self._lock:
            tid = int(timer_id)
            handle = self._timer_handles.pop(tid, None)
            if handle:
                handle.cancel()
            entry = self._timers.get(tid)
            if not entry:
                return {"cancelled": False, "id": tid}
            entry["status"] = "cancelled"
            return {"cancelled": True, "id": tid}

    def timer_cancel_all(self) -> dict[str, Any]:
        with self._lock:
            cancelled = 0
            for tid, entry in self._timers.items():
                if entry["status"] == "running":
                    entry["status"] = "cancelled"
                    h = self._timer_handles.pop(tid, None)
                    if h:
                        h.cancel()
                    cancelled += 1
            return {"cancelled_count": cancelled}

    def stopwatch_start(self, *, label: str = "Stopwatch") -> dict[str, Any]:
        with self._lock:
            sid = self._next_sw_id
            self._next_sw_id += 1
            entry = {
                "id": sid,
                "label": (label or f"Stopwatch {sid}").strip(),
                "started_mono": time.monotonic(),
                "stopped_mono": None,
                "running": True,
            }
            self._stopwatches[sid] = entry
            return self._snapshot_stopwatch(entry)

    def _snapshot_stopwatch(self, entry: dict[str, Any]) -> dict[str, Any]:
        end = entry["stopped_mono"] if entry["stopped_mono"] is not None else time.monotonic()
        elapsed = max(0.0, end - entry["started_mono"])
        return {
            "id": entry["id"],
            "label": entry["label"],
            "running": entry["running"],
            "elapsed_s": round(elapsed, 4),
        }

    def stopwatch_stop(self, stopwatch_id: int) -> dict[str, Any]:
        with self._lock:
            sid = int(stopwatch_id)
            entry = self._stopwatches.get(sid)
            if not entry:
                raise KeyError(f"Stopwatch {sid} not found")
            if entry["running"]:
                entry["stopped_mono"] = time.monotonic()
                entry["running"] = False
            return self._snapshot_stopwatch(entry)

    def stopwatch_status(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._snapshot_stopwatch(sw) for sw in self._stopwatches.values()]

    # ------------------------------------------------------------------
    # Processes & Battery / Network Telemetry
    # ------------------------------------------------------------------

    def list_processes(self, *, limit: int = 25, sort_by: str = "memory") -> list[dict[str, Any]]:
        cap = max(1, min(200, int(limit)))
        procs: list[dict[str, Any]] = []
        for p in psutil.process_iter(["pid", "name", "status", "memory_info", "cpu_percent"]):
            try:
                info = p.info
                mem_info = info.get("memory_info")
                rss_mb = round((mem_info.rss / (1024 * 1024)), 2) if mem_info else 0.0
                procs.append(
                    {
                        "pid": int(info["pid"]),
                        "name": str(info.get("name") or ""),
                        "status": str(info.get("status") or ""),
                        "memory_mb": rss_mb,
                        "cpu_percent": float(info.get("cpu_percent") or 0.0),
                    }
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        if sort_by == "cpu":
            procs.sort(key=lambda r: r["cpu_percent"], reverse=True)
        else:
            procs.sort(key=lambda r: r["memory_mb"], reverse=True)
        return procs[:cap]

    def kill_process(self, pid: int, *, confirmed: bool = False) -> dict[str, Any]:
        target_pid = int(pid)
        if not confirmed:
            return {
                "ok": False,
                "needs_confirm": True,
                "action": "win.kill_process",
                "pid": target_pid,
                "message": f"Confirmation required to terminate PID {target_pid}",
            }
        if target_pid <= 4 or target_pid == os.getpid():
            raise ValueError(f"Refusing to terminate protected PID {target_pid}")
        proc = psutil.Process(target_pid)
        name = proc.name()
        proc.terminate()
        try:
            proc.wait(timeout=2.0)
        except psutil.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)
        return {"ok": True, "pid": target_pid, "name": name}

    def battery_network_status(self) -> dict[str, Any]:
        battery_info: dict[str, Any] | None = None
        try:
            batt = psutil.sensors_battery()
            if batt is not None:
                secs = batt.secsleft
                battery_info = {
                    "percent": round(float(batt.percent), 1),
                    "power_plugged": bool(batt.power_plugged),
                    "secs_left": None if secs in (psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN) else int(secs),
                }
        except Exception:  # noqa: BLE001
            battery_info = None

        bytes_sent = 0
        bytes_recv = 0
        try:
            io = psutil.net_io_counters()
            if io is not None:
                bytes_sent = int(io.bytes_sent)
                bytes_recv = int(io.bytes_recv)
        except Exception:  # noqa: BLE001
            pass

        active_ifaces: list[dict[str, Any]] = []
        try:
            if_stats = psutil.net_if_stats()
            active_ifaces = [
                {"name": name, "is_up": st.isup, "speed_mbps": st.speed}
                for name, st in if_stats.items()
                if st.isup
            ]
        except Exception:  # noqa: BLE001
            pass

        cpu_pct = 0.0
        try:
            cpu_pct = float(psutil.cpu_percent(interval=None))
        except Exception:  # noqa: BLE001
            pass

        mem_pct = 0.0
        try:
            mem_pct = float(psutil.virtual_memory().percent)
        except Exception:  # noqa: BLE001
            pass

        return {
            "battery": battery_info,
            "network": {
                "bytes_sent": bytes_sent,
                "bytes_recv": bytes_recv,
                "active_interfaces": active_ifaces,
            },
            "cpu_percent": cpu_pct,
            "memory_percent": mem_pct,
        }
