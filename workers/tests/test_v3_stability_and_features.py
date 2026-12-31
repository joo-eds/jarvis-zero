"""Comprehensive JARVIS Zero v3.0 regression & stability suite (Tasks, Timers, Smart Web, Everything-CLI, STT, Super-NLU)."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import numpy as np

from workers.common.db_schema import init_jarvis_db
from workers.common.dispatcher import CommandDispatcher
from workers.common.dispatcher_worker import SupervisorHttpClient
from workers.productivity.tasks import TaskManager
from workers.productivity.vault import VaultManager, _fast_user_dirs_scan, everything_status
from workers.productivity.win_controls import WEB_SERVICE_URLS, WinControlsManager
from workers.stt_parser.parser import ThreeLayerParser
from workers.stt_parser.transcriber import OfflineTranscriber, SharedMicCapture


def test_task_manager_full_crud(tmp_path: Path) -> None:
    db = tmp_path / "jarvis.db"
    tm = TaskManager(db)

    t1 = tm.create_task("Kirim laporan mingguan", priority="high")
    t2 = tm.create_task("Belanja kopi")
    assert tm.stats() == {"todo": 2, "done": 0, "total": 2}
    assert t1["priority"] == "high"
    assert t1["undo_state"]["method"] == "task.delete"

    listed = tm.list_tasks(status="todo")
    assert [t["id"] for t in listed] == [t1["id"], t2["id"]]  # high priority first

    done = tm.complete_task(query="laporan")
    assert done["status"] == "done"
    assert tm.stats() == {"todo": 1, "done": 1, "total": 2}

    toggled = tm.toggle_task(t1["id"])
    assert toggled["status"] == "todo"

    tm.complete_task(task_id=t2["id"])
    cleared = tm.clear_done()
    assert cleared["deleted_count"] == 1
    assert tm.stats() == {"todo": 1, "done": 0, "total": 1}

    deleted = tm.delete_task(task_id=t1["id"])
    assert deleted["deleted"] is True
    assert tm.stats()["total"] == 0


def test_win_controls_smart_web_fallback_and_timers(tmp_path: Path) -> None:
    db = tmp_path / "jarvis.db"
    wc = WinControlsManager(db, start_menu_dirs=[], headless=True)

    # Smart web open
    res = wc.open_url("spotify", browser="chrome")
    assert res["opened"] is True
    assert res["url"] == WEB_SERVICE_URLS["spotify"]
    assert res["browser"] == "chrome"

    # Web fallback when local app is absent
    res_g = wc.launch_app("google")
    assert res_g["launched"] is True
    assert res_g["opened_web_fallback"] is True
    assert res_g["url"] == "https://www.google.com"

    # Timers start / status / cancel_all
    tm1 = wc.timer_start(label="Timer 5 menit", seconds=300)
    tm2 = wc.timer_start(label="Timer 10 menit", seconds=600)
    active = [t for t in wc.timer_status() if t["status"] == "running"]
    assert len(active) == 2
    assert tm1["id"] != tm2["id"]
    cancelled = wc.timer_cancel_all()
    assert cancelled["cancelled_count"] == 2
    assert [t for t in wc.timer_status() if t["status"] == "running"] == []
    wc.stop()


def test_everything_status_and_fast_user_dirs_scan(tmp_path: Path) -> None:
    st = everything_status()
    assert st["engine"] in ("everything_cli", "fts5_local")
    assert isinstance(st["installed"], bool)

    docs = tmp_path / "Documents"
    nested = docs / "Proyek"
    nested.mkdir(parents=True)
    target = nested / "Laporan_Skripsi_2026.pdf"
    target.write_bytes(b"%PDF-1.4 test")

    hits = _fast_user_dirs_scan([docs], "laporan skripsi", limit=5)
    assert len(hits) == 1
    assert hits[0]["file_path"] == str(target)

    vault = VaultManager(tmp_path / "j.db", tmp_path / "Vault", user_dirs=[docs])
    found = vault.search("laporan", limit=5, include_everything=True)
    assert any("Laporan_Skripsi_2026.pdf" in r["file_path"] for r in found)


def test_transcriber_defer_load_and_deadlock_free_mic_queue() -> None:
    t0 = time.perf_counter()
    tr = OfflineTranscriber(models_dir=None, model_size="medium", defer_load=True)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < 250.0
    assert tr.is_loading is False
    assert tr.is_loaded is False

    received: list[int] = []
    mic = SharedMicCapture(on_frame=lambda f: received.append(int(f.size)))
    mic._native_rate = 44100
    mic._stop_evt.clear()
    consumer = threading.Thread(target=mic._drain_queue_loop, daemon=True)
    consumer.start()
    mic._queue.put_nowait(np.zeros(4410, dtype=np.float32))
    time.sleep(0.15)
    mic._stop_evt.set()
    consumer.join(timeout=1.0)
    assert len(received) == 1
    # Resampled from 44100 -> 16000 Hz
    assert 1550 <= received[0] <= 1650


def test_supervisor_http_client_forwards_rpc() -> None:
    seen: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            assert self.path == "/rpc"
            assert self.headers.get("Authorization") == "Bearer test-secret"
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            seen.append(payload)
            body = json.dumps({"ok": True, "result": {"echo": payload["method"]}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.handle_request, daemon=True)
    t.start()
    try:
        client = SupervisorHttpClient(port, "test-secret")
        res = client.call_worker("productivity", "task.list", {"status": "todo"})
        assert res == {"echo": "task.list"}
        assert seen[0]["worker"] == "productivity"
    finally:
        srv.server_close()


def test_v3_super_nlu_real_commands_and_dispatcher_end_to_end(tmp_path: Path) -> None:
    parser = ThreeLayerParser()
    assert len(parser.intent_meta) >= 69
    assert len(parser.classifier.vocab) >= 1000

    cases: list[tuple[str, str]] = [
        ("timer nya sisa berapa?", "timer_status"),
        ("cek timer", "timer_status"),
        ("batalkan timer", "timer_cancel"),
        ("buatkan alaram untuk 5 menit", "timer_set"),
        ("setel alarm untuk 5 menit", "timer_set"),
        ("timer 10 menit", "timer_set"),
        ("buka google", "web_open"),
        ("buka youtube", "web_open"),
        ("buka spotify di chrome", "web_open"),
        ("buka github", "web_open"),
        ("buka chrome", "app_open"),
        ("buka krome", "app_open"),
        ("bukain vscode", "app_open"),
        ("tutup chrome", "app_close"),
        ("toggle_focus", "focus_pause"),
        ("jeda pomodoro", "focus_pause"),
        ("stop pomodoro", "focus_stop"),
        ("cek pomodoro", "focus_status"),
        ("mulai pomodoro 25 menit", "focus_start"),
        ("tambah tugas kirim laporan", "task_create"),
        ("buat todo belanja bulanan", "task_create"),
        ("lihat daftar tugas", "task_list"),
        ("selesaikan tugas 1", "task_complete"),
        ("hapus tugas 1", "task_delete"),
        ("konversi 10 km ke mil", "unit_convert"),
        ("ubah 30 celsius ke fahrenheit", "unit_convert"),
        ("halo jarvis", "greeting_smalltalk"),
        ("terima kasih jarvis", "greeting_smalltalk"),
        ("selamat pagi", "greeting_smalltalk"),
        ("jam berapa sekarang", "time_now"),
        ("cek baterai laptop", "sys_info"),
        ("hitung 25 kali 48", "calc_eval"),
        ("kecilin suara dikit", "win_volume"),
        ("redupin layar", "win_brightness"),
    ]
    for phrase, expected in cases:
        res = parser.parse(phrase)
        assert res.intent == expected, f"Expected {expected} for {phrase!r}, got {res.intent!r} ({res.confidence})"

    # Dispatcher E2E with real TaskManager + WinControlsManager
    db = tmp_path / "jarvis.db"
    sdb = tmp_path / "settings.sqlite"
    init_jarvis_db(db)
    tasks = TaskManager(db)
    win = WinControlsManager(db, start_menu_dirs=[], headless=True)
    focus_state = {"state": "idle", "paused": False, "remaining_s": 0}

    def caller(worker: str, method: str, params: dict[str, Any]) -> Any:
        if worker == "stt_parser" and method == "parser.parse":
            text = str(params.get("text", ""))
            r = parser.parse(text)
            return {"steps": [r.to_dict()], "chained": False}
        if worker == "productivity":
            if method == "task.create":
                return tasks.create_task(title=params["title"], priority=params.get("priority", "normal"))
            if method == "task.list":
                return {"tasks": tasks.list_tasks(status=params.get("status")), "stats": tasks.stats()}
            if method == "task.complete":
                return tasks.complete_task(task_id=params.get("id"), query=params.get("query"))
            if method == "task.delete":
                return tasks.delete_task(task_id=params.get("id"), query=params.get("query"))
            if method == "win.timer_start":
                return win.timer_start(label=params["label"], seconds=params["seconds"])
            if method == "win.timer_status":
                return {"timers": win.timer_status()}
            if method == "win.timer_cancel_all":
                return win.timer_cancel_all()
            if method == "win.open_url":
                return win.open_url(params["url"], browser=params.get("browser"))
            if method == "win.launch_app":
                return win.launch_app(params["target"])
        if worker == "automation":
            if method == "focus.status":
                return dict(focus_state)
            if method == "focus.start":
                focus_state.update({"state": "focus", "paused": False, "remaining_s": int(params.get("focus_min", 25)) * 60})
                return dict(focus_state)
            if method == "focus.pause":
                focus_state["paused"] = not focus_state["paused"]
                return dict(focus_state)
            if method == "focus.stop":
                focus_state.update({"state": "idle", "paused": False, "remaining_s": 0})
                return dict(focus_state)
        return {}

    disp = CommandDispatcher(
        db_path=db,
        settings_db_path=sdb,
        skills_dir=Path(__file__).resolve().parents[2] / "skills",
        vault_dir=tmp_path / "Vault",
        call_worker=caller,
        skip_screenshot_delay=True,
    )

    r_add = disp.execute("tambah tugas kirim laporan", skip_tts=True)
    assert r_add["action"] == "task_create"
    r_lst = disp.execute("lihat daftar tugas", skip_tts=True)
    assert len(r_lst["cards"]) == 1
    r_done = disp.execute("selesaikan tugas laporan", skip_tts=True)
    assert r_done["action"] == "task_complete"

    r_tm = disp.execute("buatkan alaram untuk 5 menit", skip_tts=True)
    assert r_tm["action"] == "timer_set"
    r_ts = disp.execute("timer nya sisa berapa?", skip_tts=True)
    assert r_ts["action"] == "timer_status" and "sisa" in r_ts["message"]
    r_tc = disp.execute("batalkan timer", skip_tts=True)
    assert r_tc["action"] == "timer_cancel"

    r_web = disp.execute("buka spotify di chrome", skip_tts=True)
    assert r_web["action"] == "web_open" and "open.spotify.com" in r_web["message"]
    r_tf = disp.execute("toggle_focus", skip_tts=True)
    assert r_tf["action"] == "focus_start"
    r_conv = disp.execute("konversi 10 km ke mil", skip_tts=True)
    assert r_conv["action"] == "unit_convert" and "6.2137" in r_conv["message"]
    r_hi = disp.execute("halo jarvis", skip_tts=True)
    assert r_hi["action"] == "greeting_smalltalk"
    win.stop()
