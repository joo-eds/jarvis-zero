"""FastAPI + WebSocket dev bridge hosting the real Python audio_wake worker & SQLite state.

Allows running and visually auditing the exact Iron Man Holo HUD in a browser
on Linux/Windows before compiling/launching the native Tauri desktop overlay.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from workers.common.paths import resolve_paths  # noqa: E402

PATHS = resolve_paths()

DEFAULT_SETTINGS: dict[str, Any] = {
    "sensitivity_multiplier": 4.0,
    "adaptive_noise_floor": True,
    "min_interval_ms": 150.0,
    "max_interval_ms": 650.0,
    "cooldown_ms": 1500.0,
    "loopback_suppression": True,
    "fallback_hotkey": "Ctrl+Alt+Space",
    "autostart_windows": True,
    "stt_model": "base",
    "silence_timeout_s": 2.0,
    "theme_variant": "ironman-holo",
    "tts_muted": False,
    "mic_muted": False,
    "sfx_enabled": True,
}


def init_sqlite() -> None:
    with sqlite3.connect(PATHS.settings_db) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )"""
        )
        cur = conn.execute("SELECT value_json FROM settings WHERE key='global'").fetchone()
        if cur is None:
            conn.execute(
                "INSERT INTO settings (key, value_json) VALUES ('global', ?)",
                (json.dumps(DEFAULT_SETTINGS),),
            )
        conn.commit()

    with sqlite3.connect(PATHS.jarvis_db) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS action_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                command_text TEXT NOT NULL,
                status TEXT NOT NULL,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                error_message TEXT,
                undo_state TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS file_index (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                file_path TEXT NOT NULL UNIQUE,
                category TEXT NOT NULL,
                size_bytes INTEGER NOT NULL DEFAULT 0,
                pinned INTEGER NOT NULL DEFAULT 0,
                indexed_at TEXT NOT NULL DEFAULT (datetime('now'))
            )"""
        )
        count = conn.execute("SELECT COUNT(*) FROM file_index").fetchone()[0]
        if count == 0:
            conn.execute(
                "INSERT INTO file_index (title, file_path, category, size_bytes, pinned) VALUES (?, ?, ?, ?, ?)",
                ("Jarvis Zero Local Vault", str(PATHS.vault_dir), "vault", 0, 0),
            )
            conn.execute(
                "INSERT INTO file_index (title, file_path, category, size_bytes, pinned) VALUES (?, ?, ?, ?, ?)",
                ("Clap Profile Config", str(PATHS.clap_profile), "config", 0, 0),
            )
            conn.execute(
                "INSERT INTO file_index (title, file_path, category, size_bytes, pinned) VALUES (?, ?, ?, ?, ?)",
                ("Action Log SQLite", str(PATHS.jarvis_db), "database", 4096, 0),
            )
        conn.commit()


def load_settings() -> dict[str, Any]:
    with sqlite3.connect(PATHS.settings_db) as conn:
        row = conn.execute("SELECT value_json FROM settings WHERE key='global'").fetchone()
        if row:
            merged = {**DEFAULT_SETTINGS, **json.loads(row[0])}
            return merged
    return dict(DEFAULT_SETTINGS)


def save_settings(payload: dict[str, Any]) -> dict[str, Any]:
    clean = {**DEFAULT_SETTINGS, **payload}
    clean["sensitivity_multiplier"] = max(1.8, min(12.0, float(clean["sensitivity_multiplier"])))
    clean["min_interval_ms"] = max(80.0, min(400.0, float(clean["min_interval_ms"])))
    clean["max_interval_ms"] = max(clean["min_interval_ms"] + 100.0, min(1200.0, float(clean["max_interval_ms"])))
    clean["cooldown_ms"] = max(300.0, min(5000.0, float(clean["cooldown_ms"])))
    clean["silence_timeout_s"] = max(1.0, min(4.0, float(clean["silence_timeout_s"])))
    if clean["stt_model"] not in ("base", "small"):
        clean["stt_model"] = "base"
    with sqlite3.connect(PATHS.settings_db) as conn:
        conn.execute(
            """INSERT INTO settings (key, value_json, updated_at)
               VALUES ('global', ?, datetime('now'))
               ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=datetime('now')""",
            (json.dumps(clean),),
        )
        conn.commit()
    return clean


def log_action(cmd: str, status: str, duration_ms: int, error_message: str | None = None) -> None:
    with sqlite3.connect(PATHS.jarvis_db) as conn:
        conn.execute(
            "INSERT INTO action_log (command_text, status, duration_ms, error_message) VALUES (?, ?, ?, ?)",
            (cmd, status, duration_ms, error_message),
        )
        conn.commit()


class AudioWorkerClient:
    def __init__(self) -> None:
        self.proc: subprocess.Popen[str] | None = None
        self.lock = threading.Lock()
        self.pending: dict[int, tuple[threading.Event, dict[str, Any] | None]] = {}
        self.next_id = 1
        self.started_at = time.time()
        self.restart_count = 0
        self.last_error: str | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: set[WebSocket] = set()

    def start(self, is_restart: bool = False) -> int:
        if is_restart:
            self.restart_count += 1
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT)
        env["JARVIS_DATA_DIR"] = str(PATHS.root)
        env.setdefault("JARVIS_AUDIO_HEADLESS", "1")
        self.proc = subprocess.Popen(
            [sys.executable, "-u", "-m", "workers.audio_wake.worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(REPO_ROOT),
            env=env,
        )
        self.started_at = time.time()
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        return self.proc.pid

    def restart(self) -> int:
        self.stop()
        return self.start(is_restart=True)

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.send("shutdown", {}, timeout=1.0)
            except Exception:  # noqa: BLE001
                pass
            self.proc.kill()
            self.proc.wait(timeout=2)
        self.proc = None

    def _broadcast(self, msg: dict[str, Any]) -> None:
        if not self.loop or not self.clients:
            return
        text = json.dumps(msg)
        for ws in list(self.clients):
            asyncio.run_coroutine_threadsafe(self._safe_send(ws, text), self.loop)

    @staticmethod
    async def _safe_send(ws: WebSocket, text: str) -> None:
        try:
            await ws.send_text(text)
        except Exception:  # noqa: BLE001
            pass

    def _read_stdout(self) -> None:
        assert self.proc is not None and self.proc.stdout is not None
        for line in self.proc.stdout:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                data = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if "id" in data and ("result" in data or "error" in data):
                req_id = data.get("id")
                with self.lock:
                    slot = self.pending.pop(req_id, None)
                if slot:
                    evt, _ = slot
                    slot_ref = (evt, data)
                    with self.lock:
                        self.pending[req_id] = slot_ref
                    evt.set()
            elif "method" in data:
                self._broadcast(
                    {
                        "type": "worker_event",
                        "worker": "audio_wake",
                        "method": data["method"],
                        "params": data.get("params", {}),
                    }
                )

    def _read_stderr(self) -> None:
        if self.proc is None or self.proc.stderr is None:
            return
        for line in self.proc.stderr:
            stripped = line.strip()
            if not stripped:
                continue
            low = stripped.lower()
            if "exception" in low or "error" in low:
                self.last_error = stripped

    def send(self, method: str, params: dict[str, Any] | None = None, timeout: float = 5.0) -> Any:
        if not self.proc or self.proc.poll() is not None or self.proc.stdin is None:
            raise RuntimeError("audio_wake worker is not running")
        with self.lock:
            req_id = self.next_id
            self.next_id += 1
            evt = threading.Event()
            self.pending[req_id] = (evt, None)
            line = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()

        if not evt.wait(timeout=timeout):
            with self.lock:
                self.pending.pop(req_id, None)
            raise TimeoutError(f"RPC timeout: {method}")

        with self.lock:
            _, data = self.pending.pop(req_id, (evt, None))
        if not data:
            return None
        if "error" in data:
            raise RuntimeError(str(data["error"].get("message", "RPC error")))
        return data.get("result")

    def list_workers(self) -> list[dict[str, Any]]:
        running = bool(self.proc and self.proc.poll() is None)
        return [
            {
                "name": "audio_wake",
                "phase": "Fase 1",
                "description": "Hybrid DSP + MFCC double-clap wake worker & 3-step trainer",
                "state": "running" if running else "crashed",
                "pid": self.proc.pid if running and self.proc else None,
                "uptime_s": int(time.time() - self.started_at) if running else 0,
                "restart_count": self.restart_count,
                "last_error": self.last_error,
            },
            {
                "name": "stt_parser",
                "phase": "Fase 2",
                "description": "Faster-Whisper INT8, Silero VAD 2s, parser 3-lapis & context stack",
                "state": "planned",
                "pid": None,
                "uptime_s": 0,
                "restart_count": 0,
                "last_error": None,
            },
            {
                "name": "productivity",
                "phase": "Fase 3",
                "description": "Notes Markdown, reminders, clipboard, Vault & python-docx",
                "state": "planned",
                "pid": None,
                "uptime_s": 0,
                "restart_count": 0,
                "last_error": None,
            },
            {
                "name": "vision",
                "phase": "Fase 3",
                "description": "Windows.Media.Ocr screen reader & zxing-cpp QR scanner",
                "state": "planned",
                "pid": None,
                "uptime_s": 0,
                "restart_count": 0,
                "last_error": None,
            },
            {
                "name": "web_oauth",
                "phase": "Fase 4",
                "description": "Web monitor, fetch, Google Calendar/Docs & Spotify OAuth2",
                "state": "planned",
                "pid": None,
                "uptime_s": 0,
                "restart_count": 0,
                "last_error": None,
            },
        ]


worker_client = AudioWorkerClient()
_last_cpu = (0, 0)
_last_net = (time.time(), 0, 0)


def read_linux_telemetry() -> dict[str, Any]:
    global _last_cpu, _last_net
    cpu_pct = 0.0
    ram_used_mb = 0.0
    ram_total_mb = 0.0
    jarvis_ram_mb = 0.0
    rx_kbps = 0.0
    tx_kbps = 0.0
    try:
        stat = Path("/proc/stat").read_text().splitlines()[0].split()[1:]
        vals = [int(x) for x in stat]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
        total = sum(vals)
        prev_idle, prev_total = _last_cpu
        _last_cpu = (idle, total)
        if prev_total > 0 and total > prev_total:
            cpu_pct = 100.0 * (1.0 - (idle - prev_idle) / (total - prev_total))
    except Exception:  # noqa: BLE001
        pass

    try:
        meminfo = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            parts = line.split()
            meminfo[parts[0].rstrip(":")] = int(parts[1])
        total_kb = meminfo.get("MemTotal", 0)
        avail_kb = meminfo.get("MemAvailable", 0)
        ram_total_mb = total_kb / 1024.0
        ram_used_mb = (total_kb - avail_kb) / 1024.0
    except Exception:  # noqa: BLE001
        pass

    pids = [os.getpid()]
    if worker_client.proc and worker_client.proc.poll() is None:
        pids.append(worker_client.proc.pid)
    for pid in pids:
        try:
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    jarvis_ram_mb += int(line.split()[1]) / 1024.0
                    break
        except Exception:  # noqa: BLE001
            pass

    try:
        rx_now = tx_now = 0
        for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
            iface, data = line.split(":", 1)
            if iface.strip() == "lo":
                continue
            cols = data.split()
            rx_now += int(cols[0])
            tx_now += int(cols[8])
        t_prev, rx_prev, tx_prev = _last_net
        now = time.time()
        dt = max(0.1, now - t_prev)
        if t_prev > 0 and rx_prev > 0:
            rx_kbps = max(0.0, (rx_now - rx_prev) / 1024.0 / dt)
            tx_kbps = max(0.0, (tx_now - tx_prev) / 1024.0 / dt)
        _last_net = (now, rx_now, tx_now)
    except Exception:  # noqa: BLE001
        pass

    return {
        "cpu_percent": round(cpu_pct, 1),
        "ram_used_mb": round(ram_used_mb, 1),
        "ram_total_mb": round(ram_total_mb, 1),
        "jarvis_ram_mb": round(jarvis_ram_mb, 1),
        "gpu_percent": None,
        "temp_celsius": None,
        "battery_percent": None,
        "net_rx_kbps": round(rx_kbps, 1),
        "net_tx_kbps": round(tx_kbps, 1),
        "online": True,
        "workers": worker_client.list_workers(),
    }


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_sqlite()
    worker_client.loop = asyncio.get_running_loop()
    worker_client.start()
    yield
    worker_client.stop()


app = FastAPI(title="JARVIS Zero Dev Bridge", lifespan=lifespan)


class RpcBody(BaseModel):
    method: str
    params: dict[str, Any] = {}


class CommandBody(BaseModel):
    command: str


@app.get("/api/settings")
def api_get_settings():
    return load_settings()


@app.put("/api/settings")
def api_put_settings(payload: dict[str, Any]):
    saved = save_settings(payload)
    try:
        worker_client.send("audio.update_config", saved)
        worker_client.send("audio.set_muted", {"muted": saved["mic_muted"]})
    except Exception as exc:  # noqa: BLE001
        worker_client.last_error = str(exc)
    log_action("update_settings", "ok", 3)
    return saved


@app.get("/api/telemetry")
def api_get_telemetry():
    return read_linux_telemetry()


@app.get("/api/workers")
def api_get_workers():
    return worker_client.list_workers()


@app.post("/api/workers/{name}/restart")
def api_restart_worker(name: str):
    if name != "audio_wake":
        raise HTTPException(status_code=400, detail=f"Worker {name} is not active in Phase 1")
    t0 = time.time()
    pid = worker_client.restart()
    log_action(f"restart_worker:{name}", "ok", int((time.time() - t0) * 1000))
    return {"pid": pid}


@app.post("/api/audio/rpc")
def api_audio_rpc(body: RpcBody):
    try:
        return worker_client.send(body.method, body.params)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/audio/toggle_mute")
def api_toggle_mute():
    cfg = load_settings()
    cfg["mic_muted"] = not cfg["mic_muted"]
    saved = save_settings(cfg)
    worker_client.send("audio.set_muted", {"muted": saved["mic_muted"]})
    return {"mic_muted": saved["mic_muted"]}


@app.post("/api/command")
def api_command(body: CommandBody):
    t0 = time.time()
    cmd = body.command.strip()
    lower = cmd.lower()
    if lower in ("tutup", "tidur", "selesai", "diam"):
        action, msg, status = "hide", "HUD disembunyikan ke System Tray.", "ok"
    elif lower in ("training", "latih tepuk", "clap wizard"):
        action, msg, status = "navigate:trainer", "Membuka Clap Training Wizard.", "ok"
    elif lower in ("settings", "pengaturan"):
        action, msg, status = "navigate:settings", "Membuka GUI Settings.", "ok"
    elif lower in ("workers", "status"):
        action, msg, status = "navigate:workers", "Membuka Workers & Diagnostik.", "ok"
    elif lower in ("test clap", "simulasi tepuk"):
        worker_client.send("trainer.cancel", {})
        res = worker_client.send("audio.inject_test_double_clap", {"interval_ms": 280})
        action = "test_clap"
        msg = (
            "Simulasi tepuk 2x diterima DSP/MFCC!"
            if res and res.get("triggered")
            else "Simulasi tepuk 2x ditolak."
        )
        status = "ok"
    else:
        action = "unrecognized_p1"
        msg = "Parser suara penuh (3-lapis + Whisper) masuk Fase 2. Coba: training, settings, workers, test clap, tutup."
        status = "info"
    ms = int((time.time() - t0) * 1000)
    log_action(cmd, status, ms)
    return {"action": action, "message": msg, "status": status, "duration_ms": ms}


@app.get("/api/actions")
def api_actions(limit: int = 25):
    with sqlite3.connect(PATHS.jarvis_db) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM action_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


@app.get("/api/vault")
def api_vault(limit: int = 12):
    with sqlite3.connect(PATHS.jarvis_db) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, title, file_path AS path, category, size_bytes, indexed_at AS updated_at, pinned FROM file_index ORDER BY pinned DESC, id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["pinned"] = bool(d["pinned"])
            out.append(d)
        return out


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    worker_client.clients.add(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        worker_client.clients.discard(ws)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8787)
