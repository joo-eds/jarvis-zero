"""Unified FastAPI + WebSocket bridge supervising all 8 JARVIS Zero workers & CommandDispatcher."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from workers.common.db_schema import (  # noqa: E402
    DEFAULT_SETTINGS,
    connect_jarvis_db,
    connect_settings_db,
    init_jarvis_db,
    init_settings_db,
    utc_now_iso,
)
from workers.common.dispatcher import CommandDispatcher  # noqa: E402
from workers.common.paths import resolve_paths  # noqa: E402

PATHS = resolve_paths()

WORKER_SPECS: list[dict[str, Any]] = [
    {
        "name": "audio_wake",
        "phase": "Fase 1",
        "module": "workers.audio_wake.worker",
        "description": "Hybrid DSP + MFCC double-clap wake worker, speaker ID & gestures",
        "lazy": False,
    },
    {
        "name": "stt_parser",
        "phase": "Fase 2",
        "module": "workers.stt_parser.worker",
        "description": "Faster-Whisper INT8, Silero VAD 2s, parser 3-lapis & context stack",
        "lazy": False,
    },
    {
        "name": "productivity",
        "phase": "Fase 3",
        "module": "workers.productivity.worker",
        "description": "Notes Markdown, reminders, clipboard, Vault, DOCX, analytics & Win controls",
        "lazy": False,
    },
    {
        "name": "vision",
        "phase": "Fase 3",
        "module": "workers.vision.worker",
        "description": "Windows.Media.Ocr screen reader & QR/barcode scanner",
        "lazy": True,
    },
    {
        "name": "web_oauth",
        "phase": "Fase 4",
        "module": "workers.web_oauth.worker",
        "description": "Web monitor, fetch, Google Calendar/Docs, Spotify OAuth2 & YouTube",
        "lazy": True,
    },
    {
        "name": "knowledge",
        "phase": "Fase 5",
        "module": "workers.knowledge.worker",
        "description": "Second Brain hybrid BM25+SVD RAG, extractive QA & knowledge graph",
        "lazy": False,
    },
    {
        "name": "automation",
        "phase": "Fase 6",
        "module": "workers.automation.worker",
        "description": "Proactive triggers, Focus Shield Pomodoro, workspaces & DAG workflows",
        "lazy": False,
    },
    {
        "name": "devtools",
        "phase": "Fase 7",
        "module": "workers.devtools.worker",
        "description": "Git status/log/diff, listening ports, processes & safe script runner",
        "lazy": True,
    },
]


def init_sqlite() -> None:
    init_settings_db(PATHS.settings_db)
    init_jarvis_db(PATHS.jarvis_db)
    conn = connect_jarvis_db(PATHS.jarvis_db)
    try:
        count = conn.execute("SELECT COUNT(*) FROM file_index").fetchone()[0]
        if count == 0:
            now = utc_now_iso()
            conn.execute(
                "INSERT INTO file_index (title, file_path, category, size_bytes, pinned, indexed_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("Jarvis Zero Local Vault", str(PATHS.vault_dir), "vault", 0, 0, now),
            )
            conn.execute(
                "INSERT INTO file_index (title, file_path, category, size_bytes, pinned, indexed_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("Clap Profile Config", str(PATHS.clap_profile), "config", 0, 0, now),
            )
            conn.execute(
                "INSERT INTO file_index (title, file_path, category, size_bytes, pinned, indexed_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("Action Log SQLite", str(PATHS.jarvis_db), "database", 4096, 0, now),
            )
            conn.commit()
    finally:
        conn.close()


def load_settings() -> dict[str, Any]:
    conn = connect_settings_db(PATHS.settings_db)
    try:
        row = conn.execute("SELECT value_json FROM settings WHERE key='global'").fetchone()
        if row:
            return {**DEFAULT_SETTINGS, **json.loads(row["value_json"])}
        return dict(DEFAULT_SETTINGS)
    finally:
        conn.close()


def save_settings(payload: dict[str, Any]) -> dict[str, Any]:
    clean = {**DEFAULT_SETTINGS, **payload}
    clean["sensitivity_multiplier"] = max(1.8, min(12.0, float(clean["sensitivity_multiplier"])))
    clean["min_interval_ms"] = max(80.0, min(400.0, float(clean["min_interval_ms"])))
    clean["max_interval_ms"] = max(clean["min_interval_ms"] + 100.0, min(1200.0, float(clean["max_interval_ms"])))
    clean["cooldown_ms"] = max(300.0, min(5000.0, float(clean["cooldown_ms"])))
    clean["silence_timeout_s"] = max(1.0, min(4.0, float(clean["silence_timeout_s"])))
    if clean["stt_model"] not in ("tiny", "base", "small", "medium"):
        clean["stt_model"] = "base"
    if clean.get("clap_sensitivity_preset") not in ("relaxed", "balanced", "strict"):
        clean["clap_sensitivity_preset"] = "balanced"
    clean["wakeword_enabled"] = bool(clean.get("wakeword_enabled", False))
    clean["wakeword_phrase"] = str(clean.get("wakeword_phrase") or "hey jarvis")
    clean["onboarding_completed"] = bool(clean.get("onboarding_completed", False))
    clean["developer_mode"] = bool(clean.get("developer_mode", False))
    clean["focus_pomodoro_min"] = max(5, min(120, int(clean["focus_pomodoro_min"])))
    clean["focus_break_min"] = max(1, min(60, int(clean["focus_break_min"])))
    clean["clipboard_poll_ms"] = max(200, min(5000, int(clean["clipboard_poll_ms"])))
    clean["speaker_verify_enabled"] = bool(clean["speaker_verify_enabled"])
    clean["triple_clap_enabled"] = bool(clean["triple_clap_enabled"])
    clean["proactive_rules_enabled"] = bool(clean["proactive_rules_enabled"])
    clean["triple_clap_command"] = str(clean.get("triple_clap_command") or "screenshot")

    conn = connect_settings_db(PATHS.settings_db)
    try:
        conn.execute(
            """INSERT INTO settings (key, value_json, updated_at)
               VALUES ('global', ?, ?)
               ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at""",
            (json.dumps(clean), utc_now_iso()),
        )
        conn.commit()
    finally:
        conn.close()
    return clean


def log_action(
    cmd: str,
    status: str,
    duration_ms: int,
    error_message: str | None = None,
    undo_state: dict[str, Any] | None = None,
) -> int:
    conn = connect_jarvis_db(PATHS.jarvis_db)
    try:
        cur = conn.execute(
            "INSERT INTO action_log (command_text, status, duration_ms, error_message, undo_state, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                cmd,
                status,
                int(duration_ms),
                error_message,
                json.dumps(undo_state) if undo_state is not None else None,
                utc_now_iso(),
            ),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


@dataclass
class ManagedWorker:
    name: str
    phase: str
    module: str
    description: str
    lazy: bool
    proc: subprocess.Popen[str] | None = None
    state: str = "stopped"
    started_at: float = 0.0
    restart_count: int = 0
    last_error: str | None = None
    desired_running: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)
    pending: dict[int, tuple[threading.Event, dict[str, Any] | None]] = field(default_factory=dict)
    next_id: int = 1


class MultiWorkerSupervisor:
    """Supervises all 8 Python sidecar workers over NDJSON JSON-RPC 2.0."""

    def __init__(self) -> None:
        self.workers: dict[str, ManagedWorker] = {
            spec["name"]: ManagedWorker(
                name=spec["name"],
                phase=spec["phase"],
                module=spec["module"],
                description=spec["description"],
                lazy=bool(spec.get("lazy", False)),
            )
            for spec in WORKER_SPECS
        }
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: set[WebSocket] = set()
        self._stop_event = threading.Event()
        self._monitor_thread: threading.Thread | None = None
        self._sticky_cards: dict[str, dict[str, Any]] = {}

    def start_initial_workers(self) -> None:
        self._stop_event.clear()
        lazy_enabled = os.environ.get("JARVIS_BRIDGE_LAZY_WORKERS", "1") != "0"
        for spec in WORKER_SPECS:
            if lazy_enabled and spec.get("lazy", False):
                continue
            try:
                self.start_worker(spec["name"], is_restart=False)
            except Exception as exc:  # noqa: BLE001
                self.workers[spec["name"]].state = "crashed"
                self.workers[spec["name"]].last_error = str(exc)

        if self._monitor_thread is None or not self._monitor_thread.is_alive():
            self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
            self._monitor_thread.start()

    def _build_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO_ROOT)
        env["JARVIS_DATA_DIR"] = str(PATHS.root)
        env.setdefault("JARVIS_AUDIO_HEADLESS", "1")
        if os.environ.get("JARVIS_BRIDGE_HEADLESS", "") == "1" or env.get("JARVIS_AUDIO_HEADLESS") == "1":
            env.setdefault("JARVIS_PRODUCTIVITY_HEADLESS", "1")
            env.setdefault("JARVIS_VISION_HEADLESS", "1")
            env.setdefault("JARVIS_CLIPBOARD_DISABLED", "1")
            env.setdefault("JARVIS_WEB_MONITOR_POLL", "0")
        return env

    def start_worker(self, name: str, *, is_restart: bool = False) -> int:
        slot = self.workers.get(name)
        if slot is None:
            raise KeyError(f"Unknown worker: {name}")
        with slot.lock:
            if slot.proc is not None and slot.proc.poll() is None:
                return slot.proc.pid
            if is_restart:
                slot.restart_count += 1
            slot.state = "starting"
            slot.desired_running = True
            creationflags = 0x08000000 if sys.platform == "win32" else 0
            proc = subprocess.Popen(
                [sys.executable, "-u", "-m", slot.module],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                cwd=str(REPO_ROOT),
                env=self._build_env(),
                creationflags=creationflags,
            )
            slot.proc = proc
            slot.started_at = time.time()
            slot.state = "running"
            threading.Thread(target=self._read_stdout, args=(slot, proc), daemon=True).start()
            threading.Thread(target=self._read_stderr, args=(slot, proc), daemon=True).start()
            return proc.pid

    def restart_worker(self, name: str) -> int:
        self.stop_worker(name)
        return self.start_worker(name, is_restart=True)

    def stop_worker(self, name: str) -> None:
        slot = self.workers.get(name)
        if slot is None:
            return
        slot.desired_running = False
        proc = slot.proc
        if proc is not None and proc.poll() is None:
            try:
                self.send(name, "shutdown", {}, timeout=1.0, auto_start=False)
            except Exception:  # noqa: BLE001
                pass
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=2.0)
                except Exception:  # noqa: BLE001
                    pass
        slot.proc = None
        slot.state = "stopped"

    def stop_all(self) -> None:
        self._stop_event.set()
        for name in list(self.workers.keys()):
            self.stop_worker(name)
        if self._monitor_thread is not None and self._monitor_thread.is_alive():
            self._monitor_thread.join(timeout=0.5)

    def _monitor_loop(self) -> None:
        while not self._stop_event.wait(0.25):
            for name, slot in self.workers.items():
                if not slot.desired_running:
                    continue
                proc = slot.proc
                if proc is not None:
                    rc = proc.poll()
                    if rc is not None:
                        slot.state = "crashed"
                        slot.last_error = slot.last_error or f"Exited unexpectedly with code {rc}"
                        slot.proc = None
                        try:
                            self.start_worker(name, is_restart=True)
                        except Exception as exc:  # noqa: BLE001
                            slot.last_error = str(exc)

    def broadcast(self, msg: dict[str, Any]) -> None:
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

    def _read_stdout(self, slot: ManagedWorker, proc: subprocess.Popen[str]) -> None:
        if proc.stdout is None:
            return
        for line in proc.stdout:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                data = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if "id" in data and ("result" in data or "error" in data):
                req_id = data.get("id")
                with slot.lock:
                    pending_slot = slot.pending.pop(req_id, None)
                    if pending_slot is not None:
                        evt, _ = pending_slot
                        slot.pending[req_id] = (evt, data)
                        evt.set()
            elif "method" in data:
                method = str(data["method"])
                params = data.get("params", {})
                self.broadcast(
                    {
                        "type": "worker_event",
                        "worker": slot.name,
                        "method": method,
                        "params": params,
                    }
                )
                if slot.name == "audio_wake" and method == "clap.detected":
                    self.broadcast({"type": "summoned", "reason": "clap.detected"})

    def _read_stderr(self, slot: ManagedWorker, proc: subprocess.Popen[str]) -> None:
        if proc.stderr is None:
            return
        for line in proc.stderr:
            stripped = line.strip()
            if not stripped:
                continue
            low = stripped.lower()
            if "exception" in low or "error" in low:
                slot.last_error = stripped

    def send(
        self,
        worker: str,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 12.0,
        auto_start: bool = True,
    ) -> Any:
        slot = self.workers.get(worker)
        if slot is None:
            raise KeyError(f"Unknown worker '{worker}'")
        if (slot.proc is None or slot.proc.poll() is not None) and auto_start:
            self.start_worker(worker, is_restart=False)
        if slot.proc is None or slot.proc.poll() is not None or slot.proc.stdin is None:
            raise RuntimeError(f"Worker '{worker}' is not running")

        with slot.lock:
            req_id = slot.next_id
            slot.next_id += 1
            evt = threading.Event()
            slot.pending[req_id] = (evt, None)
            line = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
            slot.proc.stdin.write(line + "\n")
            slot.proc.stdin.flush()

        if not evt.wait(timeout=timeout):
            with slot.lock:
                slot.pending.pop(req_id, None)
            raise TimeoutError(f"RPC timeout: {worker}.{method}")

        with slot.lock:
            _, data = slot.pending.pop(req_id, (evt, None))
        if not data:
            return None
        if "error" in data:
            raise RuntimeError(str(data["error"].get("message", "RPC error")))
        return data.get("result")

    def list_workers(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for spec in WORKER_SPECS:
            slot = self.workers[spec["name"]]
            running = bool(slot.proc and slot.proc.poll() is None)
            state = "running" if running else slot.state
            out.append(
                {
                    "name": slot.name,
                    "phase": slot.phase,
                    "description": slot.description,
                    "state": state,
                    "pid": slot.proc.pid if running and slot.proc else None,
                    "uptime_s": int(time.time() - slot.started_at) if running else 0,
                    "restart_count": slot.restart_count,
                    "last_error": slot.last_error,
                }
            )
        return out


supervisor = MultiWorkerSupervisor()
dispatcher = CommandDispatcher(
    db_path=PATHS.jarvis_db,
    settings_db_path=PATHS.settings_db,
    skills_dir=REPO_ROOT / "skills",
    vault_dir=PATHS.vault_dir,
    call_worker=lambda w, m, p: supervisor.send(w, m, p),
    skip_screenshot_delay=True,
)
# Compatibility alias for callers inspecting audio worker client directly
worker_client = supervisor
_last_cpu = (0, 0)
_last_net = (time.time(), 0, 0)


def collect_telemetry() -> dict[str, Any]:
    global _last_cpu, _last_net
    cpu_pct = 0.0
    ram_used_mb = 0.0
    ram_total_mb = 0.0
    jarvis_ram_mb = 0.0
    rx_kbps = 0.0
    tx_kbps = 0.0
    temp_c: float | None = None
    battery_pct: float | None = None
    online = True

    try:
        import psutil

        cpu_pct = float(psutil.cpu_percent(interval=None))
        vm = psutil.virtual_memory()
        ram_total_mb = vm.total / (1024.0 * 1024.0)
        ram_used_mb = vm.used / (1024.0 * 1024.0)

        pids = [os.getpid()]
        for w in supervisor.list_workers():
            if w["pid"]:
                pids.append(int(w["pid"]))
        for pid in pids:
            try:
                jarvis_ram_mb += psutil.Process(pid).memory_info().rss / (1024.0 * 1024.0)
            except Exception:  # noqa: BLE001
                pass

        net = psutil.net_io_counters()
        t_prev, rx_prev, tx_prev = _last_net
        now = time.time()
        dt = max(0.1, now - t_prev)
        if t_prev > 0 and rx_prev > 0:
            rx_kbps = max(0.0, (net.bytes_recv - rx_prev) / 1024.0 / dt)
            tx_kbps = max(0.0, (net.bytes_sent - tx_prev) / 1024.0 / dt)
        _last_net = (now, net.bytes_recv, net.bytes_sent)
        online = net.bytes_recv > 0

        try:
            bat = psutil.sensors_battery()
            if bat is not None:
                battery_pct = round(float(bat.percent), 1)
        except Exception:  # noqa: BLE001
            battery_pct = None

        if hasattr(psutil, "sensors_temperatures"):
            try:
                temps = psutil.sensors_temperatures() or {}
                vals = [
                    float(entry.current)
                    for entries in temps.values()
                    for entry in entries
                    if getattr(entry, "current", None) and 0.0 < float(entry.current) < 120.0
                ]
                if vals:
                    temp_c = round(max(vals), 1)
            except Exception:  # noqa: BLE001
                temp_c = None
    except Exception:  # noqa: BLE001
        # Linux /proc fallback when psutil is unavailable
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

    return {
        "cpu_percent": round(cpu_pct, 1),
        "ram_used_mb": round(ram_used_mb, 1),
        "ram_total_mb": round(ram_total_mb, 1),
        "jarvis_ram_mb": round(jarvis_ram_mb, 1),
        "gpu_percent": None,
        "temp_celsius": temp_c,
        "battery_percent": battery_pct,
        "net_rx_kbps": round(rx_kbps, 1),
        "net_tx_kbps": round(tx_kbps, 1),
        "online": online,
        "workers": supervisor.list_workers(),
    }


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_sqlite()
    supervisor.loop = asyncio.get_running_loop()
    if os.environ.get("JARVIS_BRIDGE_NO_AUTOSTART", "0") != "1":
        supervisor.start_initial_workers()
    yield
    supervisor.stop_all()


app = FastAPI(title="JARVIS Zero Unified Bridge (Phases 1-7)", lifespan=lifespan)


class RpcBody(BaseModel):
    method: str
    params: dict[str, Any] = {}


class CommandBody(BaseModel):
    command: str
    prev_hwnd: int = 0
    confirmed: bool = False
    region: dict[str, int] | None = None
    cards_context: list[dict[str, Any]] | None = None


class ConfirmBody(BaseModel):
    command: str
    approved: bool = True
    prev_hwnd: int = 0
    region: dict[str, int] | None = None
    cards_context: list[dict[str, Any]] | None = None


class DisambiguateBody(BaseModel):
    choice: int | str
    prev_hwnd: int = 0
    confirmed: bool = False


class FillSlotBody(BaseModel):
    intent: str
    slot_name: str
    value: str
    slots: dict[str, Any] | None = None
    prev_hwnd: int = 0
    confirmed: bool = False


class UndoBody(BaseModel):
    action_id: int | None = None


class PinBody(BaseModel):
    id: int
    pinned: bool | None = None


class StickyBody(BaseModel):
    card_id: str | None = None
    id: int | str | None = None
    title: str = "Sticky Holo"
    content: str = ""
    path: str | None = None


class SkillToggleBody(BaseModel):
    enabled: bool = True


class SkillRunBody(BaseModel):
    intent: str
    params: dict[str, Any] = {}


class SttInjectBody(BaseModel):
    text: str
    language: str = "id"


@app.get("/api/settings")
def api_get_settings():
    return load_settings()


@app.put("/api/settings")
def api_put_settings(payload: dict[str, Any]):
    try:
        saved = save_settings(payload)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid settings payload: {exc}") from exc
    try:
        supervisor.send("audio_wake", "audio.update_config", saved)
        supervisor.send("audio_wake", "audio.set_muted", {"muted": saved["mic_muted"]})
        supervisor.send(
            "audio_wake",
            "gesture.configure",
            {
                "triple_clap_enabled": saved["triple_clap_enabled"],
                "triple_clap_command": saved["triple_clap_command"],
            },
        )
    except Exception as exc:  # noqa: BLE001
        supervisor.workers["audio_wake"].last_error = str(exc)
    try:
        supervisor.send("stt_parser", "tts.set_muted", {"muted": saved["tts_muted"]})
    except Exception:  # noqa: BLE001
        pass
    log_action("update_settings", "ok", 3)
    return saved


@app.get("/api/telemetry")
def api_get_telemetry():
    return collect_telemetry()


@app.get("/api/workers")
def api_get_workers():
    return supervisor.list_workers()


@app.post("/api/workers/{name}/restart")
def api_restart_worker(name: str):
    if name not in supervisor.workers:
        raise HTTPException(status_code=404, detail=f"Unknown worker: {name}")
    t0 = time.time()
    pid = supervisor.restart_worker(name)
    log_action(f"restart_worker:{name}", "ok", int((time.time() - t0) * 1000))
    return {"pid": pid, "worker": name}


@app.post("/api/worker/{name}/rpc")
def api_worker_rpc(name: str, body: RpcBody):
    if name not in supervisor.workers:
        raise HTTPException(status_code=404, detail=f"Unknown worker: {name}")
    try:
        return supervisor.send(name, body.method, body.params)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/audio/rpc")
def api_audio_rpc(body: RpcBody):
    try:
        return supervisor.send("audio_wake", body.method, body.params)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/audio/toggle_mute")
def api_toggle_mute():
    cfg = load_settings()
    cfg["mic_muted"] = not cfg["mic_muted"]
    saved = save_settings(cfg)
    try:
        supervisor.send("audio_wake", "audio.set_muted", {"muted": saved["mic_muted"]})
    except Exception:  # noqa: BLE001
        pass
    return {"mic_muted": saved["mic_muted"]}


@app.post("/api/command")
def api_command(body: CommandBody):
    return dispatcher.execute(
        body.command,
        prev_hwnd=body.prev_hwnd,
        confirmed=body.confirmed,
        region=body.region,
        cards_context=body.cards_context,
    )


@app.post("/api/confirm")
def api_confirm(body: ConfirmBody):
    if not body.approved:
        log_action(f"cancel:{body.command}", "info", 0)
        return {
            "action": "cancelled",
            "message": "Aksi dibatalkan oleh pengguna.",
            "status": "info",
            "duration_ms": 0,
            "prev_hwnd": body.prev_hwnd,
        }
    return dispatcher.execute(
        body.command,
        prev_hwnd=body.prev_hwnd,
        confirmed=True,
        region=body.region,
        cards_context=body.cards_context,
    )


@app.post("/api/undo")
def api_undo(body: UndoBody | None = None):
    aid = body.action_id if body else None
    return dispatcher.undo(action_id=aid)


@app.get("/api/context")
def api_context():
    try:
        return supervisor.send("stt_parser", "context.list", {})
    except Exception:  # noqa: BLE001
        conn = connect_jarvis_db(PATHS.jarvis_db)
        try:
            rows = conn.execute("SELECT payload_json FROM context_history ORDER BY id DESC LIMIT 10").fetchall()
            items = [json.loads(r["payload_json"]) for r in rows]
            return {"items": items, "count": len(items), "max_items": 10}
        finally:
            conn.close()


@app.post("/api/disambiguate")
def api_disambiguate(body: DisambiguateBody):
    return dispatcher.resolve_disambiguation(
        body.choice,
        prev_hwnd=body.prev_hwnd,
        confirmed=body.confirmed,
    )


@app.post("/api/fill_slot")
def api_fill_slot(body: FillSlotBody):
    return dispatcher.fill_slot(
        intent=body.intent,
        slot_name=body.slot_name,
        value=body.value,
        slots=body.slots,
        prev_hwnd=body.prev_hwnd,
        confirmed=body.confirmed,
    )


@app.get("/api/actions")
def api_actions(limit: int = 25):
    conn = connect_jarvis_db(PATHS.jarvis_db)
    try:
        rows = conn.execute("SELECT * FROM action_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.get("/api/vault")
def api_vault(limit: int = 12):
    conn = connect_jarvis_db(PATHS.jarvis_db)
    try:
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
    finally:
        conn.close()


@app.post("/api/vault/pin")
def api_vault_pin(body: PinBody):
    conn = connect_jarvis_db(PATHS.jarvis_db)
    try:
        row = conn.execute("SELECT id, pinned FROM file_index WHERE id = ?", (int(body.id),)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail=f"Vault item {body.id} not found")
        next_pinned = (not bool(row["pinned"])) if body.pinned is None else bool(body.pinned)
        conn.execute("UPDATE file_index SET pinned = ? WHERE id = ?", (1 if next_pinned else 0, int(body.id)))
        conn.commit()
        return {"id": int(body.id), "pinned": next_pinned}
    finally:
        conn.close()


@app.post("/api/vault/sticky")
def api_vault_sticky(body: StickyBody):
    cid = body.card_id or (f"card-{body.id}" if body.id is not None else f"sticky-{int(time.time() * 1000)}")
    card = {
        "card_id": cid,
        "id": body.id,
        "title": body.title,
        "content": body.content,
        "path": body.path,
        "created_at": utc_now_iso(),
    }
    supervisor._sticky_cards[cid] = card
    supervisor.broadcast({"type": "worker_event", "worker": "bridge", "method": "sticky.opened", "params": card})
    return card


@app.get("/api/sticky/{card_id}")
def api_get_sticky(card_id: str):
    card = supervisor._sticky_cards.get(card_id)
    if card is None:
        raise HTTPException(status_code=404, detail=f"Sticky card {card_id} not found")
    return card


@app.get("/api/skills")
def api_get_skills():
    return {"skills": dispatcher.plugin_manager.list_skills()}


@app.post("/api/skills/{skill_id}/toggle")
def api_toggle_skill(skill_id: str, body: SkillToggleBody):
    try:
        return dispatcher.plugin_manager.set_enabled(skill_id, body.enabled)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/skills/{skill_id}/run")
def api_run_skill(skill_id: str, body: SkillRunBody):
    try:
        return dispatcher.plugin_manager.execute(skill_id, body.intent, body.params)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/stt/inject")
def api_stt_inject(body: SttInjectBody):
    try:
        return supervisor.send("stt_parser", "stt.inject_utterance", {"text": body.text, "language": body.language})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/stt/start")
def api_stt_start(params: dict[str, Any] | None = None):
    try:
        return supervisor.send("stt_parser", "stt.start_listening", params or {})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/stt/flush")
def api_stt_flush():
    try:
        return supervisor.send("stt_parser", "stt.flush_now", {})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/stt/cancel")
def api_stt_cancel():
    try:
        return supervisor.send("stt_parser", "stt.cancel", {})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# v2.0 Model Manager, Mic Switcher, False-Trigger Blacklist, Self-Learning, Routines, & Safe Preview
@app.get("/api/models/status")
def api_models_status():
    try:
        return supervisor.send("stt_parser", "models.status", {})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/models/download")
def api_models_download(body: dict[str, Any] | None = None):
    try:
        return supervisor.send("stt_parser", "models.download", body or {})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/audio/devices")
def api_audio_devices():
    try:
        return supervisor.send("audio_wake", "audio.list_devices", {})
    except Exception as exc:  # noqa: BLE001
        return {"devices": [], "error": str(exc)}


@app.post("/api/audio/device")
def api_audio_select_device(body: dict[str, Any]):
    idx = body.get("device_index")
    out: dict[str, Any] = {}
    try:
        out["audio_wake"] = supervisor.send("audio_wake", "audio.select_device", {"device_index": idx})
    except Exception as exc:  # noqa: BLE001
        out["audio_wake_error"] = str(exc)
    try:
        out["stt_parser"] = supervisor.send("stt_parser", "stt.select_device", {"device_index": idx})
    except Exception as exc:  # noqa: BLE001
        out["stt_parser_error"] = str(exc)
    return out


@app.post("/api/audio/false-trigger")
def api_audio_false_trigger():
    try:
        return supervisor.send("audio_wake", "audio.mark_false_trigger", {})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/nlu/corrections")
def api_nlu_corrections(limit: int = 50):
    try:
        return supervisor.send("stt_parser", "nlu.list_corrections", {"limit": limit})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/nlu/corrections")
def api_nlu_learn(body: dict[str, Any]):
    try:
        return supervisor.send("stt_parser", "nlu.learn_correction", body)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/routines")
def api_routines_list():
    try:
        presets = supervisor.send("automation", "routines.presets", {})
        routines = supervisor.send("automation", "routines.list", {})
        return {"presets": presets.get("presets", []), "routines": routines.get("routines", [])}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/routines")
def api_routines_save(body: dict[str, Any]):
    try:
        return supervisor.send("automation", "routines.save", body)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/routines/parse")
def api_routines_parse(body: dict[str, Any]):
    try:
        return supervisor.send("automation", "routines.parse_text", {"text": str(body.get("text", ""))})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/routines/{routine_id}/toggle")
def api_routines_toggle(routine_id: int, body: dict[str, Any]):
    try:
        return supervisor.send("automation", "routines.toggle", {"id": routine_id, "enabled": bool(body.get("enabled", True))})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/routines/{routine_id}")
def api_routines_delete(routine_id: int):
    try:
        return supervisor.send("automation", "routines.delete", {"id": routine_id})
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/routines/{routine_id}/run")
def api_routines_run(routine_id: int):
    try:
        ran = supervisor.send("automation", "routines.run", {"id": routine_id})
        return dispatcher._execute_queued_routine_steps(ran)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/routines/run-preset")
def api_routines_run_preset(body: dict[str, Any]):
    try:
        ran = supervisor.send("automation", "routines.run", {"name_or_phrase": str(body.get("name", ""))})
        return dispatcher._execute_queued_routine_steps(ran)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _is_safe_local_path(target: Path) -> bool:
    try:
        resolved = target.resolve()
    except Exception:  # noqa: BLE001
        return False
    allowed_roots = [PATHS.vault_dir.resolve()]
    home = Path.home()
    for sub in ("Desktop", "Documents", "Downloads", "Pictures"):
        d = home / sub
        if d.exists():
            allowed_roots.append(d.resolve())
    return any(str(resolved).startswith(str(root)) for root in allowed_roots)


@app.get("/api/file/preview")
def api_file_preview(path: str):
    from fastapi.responses import FileResponse

    target = Path(path)
    if not _is_safe_local_path(target) or not target.is_file():
        raise HTTPException(status_code=404, detail="File preview unavailable")
    if target.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        raise HTTPException(status_code=400, detail="Unsupported image format")
    return FileResponse(str(target))


@app.post("/api/folder/peek")
def api_folder_peek(body: dict[str, Any]):
    target = Path(str(body.get("path", "")))
    if not _is_safe_local_path(target) or not target.is_dir():
        return {"path": str(target), "items": []}
    items = []
    for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:24]:
        items.append(
            {
                "name": entry.name,
                "path": str(entry),
                "is_dir": entry.is_dir(),
                "extension": entry.suffix.lower() if entry.is_file() else "",
                "size_bytes": entry.stat().st_size if entry.is_file() else 0,
            }
        )
    return {"path": str(target), "items": items}


@app.post("/api/file/open")
def api_file_open(body: dict[str, Any]):
    raw = str(body.get("path", "")).strip()
    if raw.startswith(("http://", "https://")):
        return {"opened": True, "url": raw, "mode": "browser"}
    target = Path(raw)
    if not _is_safe_local_path(target) or not target.exists():
        raise HTTPException(status_code=404, detail="Path not accessible")
    if os.environ.get("JARVIS_BRIDGE_HEADLESS") == "1":
        return {"opened": True, "path": str(target), "simulated": True}
    if sys.platform == "win32":
        os.startfile(str(target))  # noqa: S606
    return {"opened": True, "path": str(target), "simulated": False}


# v3.0 Tasks, Live Timers & Everything-CLI Status
@app.get("/api/tasks")
def api_tasks_list(status: str | None = None, limit: int = 50):
    params: dict[str, Any] = {"limit": limit}
    if status:
        params["status"] = status
    return supervisor.send("productivity", "task.list", params)


@app.post("/api/tasks")
def api_tasks_create(body: dict[str, Any]):
    title = str(body.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="title is required")
    return supervisor.send(
        "productivity",
        "task.create",
        {
            "title": title,
            "priority": str(body.get("priority") or "normal"),
            "notes": str(body.get("notes") or ""),
            "due_at": body.get("due_at"),
        },
    )


@app.post("/api/tasks/{task_id}/toggle")
def api_tasks_toggle(task_id: int):
    return supervisor.send("productivity", "task.toggle", {"id": task_id})


@app.post("/api/tasks/complete")
def api_tasks_complete(body: dict[str, Any]):
    return supervisor.send(
        "productivity",
        "task.complete",
        {"id": body.get("id"), "query": body.get("query")},
    )


@app.delete("/api/tasks/{task_id}")
def api_tasks_delete(task_id: int):
    return supervisor.send("productivity", "task.delete", {"id": task_id})


@app.get("/api/timers")
def api_timers_list():
    res = supervisor.send("productivity", "win.timer_status", {})
    timers = [t for t in (res.get("timers") or []) if t.get("status") == "running"]
    return {"timers": timers}


@app.post("/api/timers/{timer_id}/cancel")
def api_timers_cancel(timer_id: int):
    return supervisor.send("productivity", "win.timer_cancel", {"id": timer_id})


@app.get("/api/vault/everything-status")
def api_everything_status():
    return supervisor.send("productivity", "vault.everything_status", {})


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    supervisor.clients.add(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        supervisor.clients.discard(ws)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8787)
