"""Comprehensive tests for Milestone M3 — productivity Phase 4 modules (analytics, win_controls, macros)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import openpyxl
import pytest

from workers.common.paths import resolve_paths
from workers.common.rpc import JsonRpcServer
from workers.productivity import analytics
from workers.productivity.macros import MacroManager
from workers.productivity.p4_handlers import register_handlers
from workers.productivity.win_controls import WinControlsManager


def test_no_print_statements_in_productivity_p4() -> None:
    prod_dir = Path(__file__).resolve().parents[1] / "productivity"
    for name in ("analytics.py", "win_controls.py", "macros.py", "p4_handlers.py"):
        text = (prod_dir / name).read_text(encoding="utf-8")
        assert "print(" not in text, f"Found forbidden print() in {name}"


def test_analytics_csv_xlsx_text_json_diff_and_hash(tmp_path: Path) -> None:
    csv_text = "name,score,hours\nalpha,10,2\nbeta,20,4\ngamma,30,6\ndelta,40,8\n"
    res = analytics.csv_stats(csv_text)
    assert res["row_count"] == 4
    assert "score" in res["numeric_columns"]
    assert "name" not in res["numeric_columns"]
    sc = res["numeric_columns"]["score"]
    assert sc["count"] == 4
    assert sc["sum"] == 100.0
    assert sc["avg"] == 25.0
    assert sc["min"] == 10.0
    assert sc["max"] == 40.0
    assert sc["median"] == 25.0
    assert sc["stddev"] == pytest.approx(12.909944, rel=1e-4)
    assert len(sc["bins"]) >= 1
    assert sum(b["count"] for b in sc["bins"]) == 4

    # Real XLSX workbook
    xlsx_path = tmp_path / "metrics.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Metrics"
    ws.append(["item", "latency_ms"])
    ws.append(["a", 10])
    ws.append(["b", 20])
    ws.append(["c", 30])
    wb.save(str(xlsx_path))
    wb.close()

    xlsx_res = analytics.csv_stats(str(xlsx_path), sheet_name="Metrics")
    assert xlsx_res["numeric_columns"]["latency_ms"]["avg"] == 20.0
    assert xlsx_res["numeric_columns"]["latency_ms"]["sum"] == 60.0

    # Text stats
    txt = "Jarvis zero runs offline.\nJarvis parses commands offline! Fast and clean?"
    tstats = analytics.text_stats(txt)
    assert tstats["words"] == 11
    assert tstats["lines"] == 2
    assert tstats["sentences"] == 3
    assert tstats["reading_time_min"] == round(11 / 200.0, 2)
    assert tstats["top_words"][0]["word"] in ("jarvis", "offline")
    assert tstats["top_words"][0]["count"] == 2

    # JSON formatter / validator
    ok_json = analytics.json_format('{"b":1,"a":[2,3]}')
    assert ok_json["valid"] is True
    assert '"a": [' in ok_json["formatted"]

    bad_json = analytics.json_format('{\n  "a": 1,\n  "b": bad\n}')
    assert bad_json["valid"] is False
    assert bad_json["line"] == 3
    assert bad_json["column"] >= 7

    # Text diff
    diff = analytics.text_diff("line1\nline2\nline3\n", "line1\nline2_mod\nline3\nline4\n")
    assert diff["identical"] is False
    assert diff["added"] == 2
    assert diff["removed"] == 1
    assert diff["unchanged"] == 2
    assert "--- a" in diff["unified"]
    assert "+line4" in diff["unified"]

    # File hash
    target = tmp_path / "sample.bin"
    payload = b"jarvis-zero-binary-payload" * 5000
    target.write_bytes(payload)
    hashes = analytics.file_hash(target)
    assert hashes["size_bytes"] == len(payload)
    assert hashes["hashes"]["sha256"] == hashlib.sha256(payload).hexdigest()
    assert hashes["hashes"]["md5"] == hashlib.md5(payload).hexdigest()

    with pytest.raises(FileNotFoundError):
        analytics.file_hash(tmp_path / "missing.bin")


def test_win_controls_aliases_launch_timers_processes_and_confirmations(tmp_path: Path) -> None:
    start_menu = tmp_path / "StartMenu"
    (start_menu / "Dev").mkdir(parents=True)
    fake_exe = start_menu / "Dev" / "code.exe"
    fake_exe.write_bytes(b"MZ")
    fake_lnk = start_menu / "Notepad.lnk"
    fake_lnk.write_bytes(b"LNK")
    (start_menu / "Uninstall Code.lnk").write_bytes(b"LNK")

    spawned: list[list[str]] = []
    timer_events: list[tuple[str, dict[str, Any]]] = []

    mgr = WinControlsManager(
        tmp_path / "jarvis.db",
        start_menu_dirs=[start_menu],
        headless=True,
        notify_fn=lambda m, p: timer_events.append((m, p)),
        process_spawner=lambda cmd: (spawned.append(cmd), 4242)[1],
    )
    try:
        idx_res = mgr.index_start_menu()
        assert idx_res["indexed"] == 2
        assert "code" in idx_res["aliases"]
        assert "notepad" in idx_res["aliases"]
        assert "uninstall code" not in idx_res["aliases"]

        # Custom alias CRUD & preservation across re-index
        mgr.add_alias("editor", str(fake_exe))
        mgr.add_alias("code", "/custom/override/code.exe")
        mgr.index_start_menu()
        assert mgr.resolve_app("code") == "/custom/override/code.exe"
        assert mgr.resolve_app("editor") == str(fake_exe)
        assert len(mgr.list_aliases(query="edit")) == 1

        launch_res = mgr.launch_app("editor", args=["--new-window"])
        assert launch_res["launched"] is True
        assert spawned[-1] == [str(fake_exe), "--new-window"]

        assert mgr.remove_alias("editor")["removed"] is True

        # Volume / mute / brightness / radios (headless safe)
        assert mgr.set_volume(140)["volume_percent"] == 100
        assert mgr.get_volume()["volume_percent"] == 100
        assert mgr.set_mute(True)["muted"] is True
        assert mgr.set_brightness(45)["brightness_percent"] == 45
        assert mgr.get_brightness()["brightness_percent"] == 45
        assert mgr.toggle_wifi(False)["wifi_enabled"] is False
        assert mgr.toggle_bluetooth(False)["bluetooth_enabled"] is False

        # Destructive OS actions require confirmation
        assert mgr.lock_workstation(confirmed=False)["needs_confirm"] is True
        assert mgr.lock_workstation(confirmed=True)["ok"] is True
        assert mgr.sleep_system(confirmed=False)["needs_confirm"] is True
        assert mgr.sleep_system(confirmed=True)["ok"] is True

        # Protected PID rejection & confirmed kill on real harmless subprocess
        with pytest.raises(ValueError):
            mgr.kill_process(os.getpid(), confirmed=True)
        assert mgr.kill_process(99999, confirmed=False)["needs_confirm"] is True

        victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
        try:
            killed = mgr.kill_process(victim.pid, confirmed=True)
            assert killed["ok"] is True
            assert killed["pid"] == victim.pid
        finally:
            if victim.poll() is None:
                victim.kill()
                victim.wait(timeout=2)

        # Timers & stopwatches
        t = mgr.timer_start(label="Tea", seconds=0.06)
        assert t["status"] == "running"
        time.sleep(0.15)
        assert any(m == "win.timer_done" and p["label"] == "Tea" for m, p in timer_events)

        t2 = mgr.timer_start(label="CancelMe", seconds=10.0)
        assert mgr.timer_cancel(t2["id"])["cancelled"] is True

        sw = mgr.stopwatch_start(label="Bench")
        time.sleep(0.03)
        stopped = mgr.stopwatch_stop(sw["id"])
        assert stopped["running"] is False
        assert stopped["elapsed_s"] >= 0.02

        # Live psutil processes & telemetry
        procs = mgr.list_processes(limit=5)
        assert 1 <= len(procs) <= 5
        status = mgr.battery_network_status()
        assert "network" in status
        assert status["network"]["bytes_sent"] >= 0
    finally:
        mgr.stop()


def test_macros_and_p4_handlers_rpc_dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_WIN_HEADLESS", "1")
    paths = resolve_paths()

    mm = MacroManager(paths.jarvis_db)
    created = mm.create_macro(
        "Mode Kerja",
        ["buka {{editor}}", "set volume 30", {"method": "win.status", "params": {}}],
    )
    assert created["trigger_phrase"] == "mode kerja"
    assert len(mm.list_macros()) == 1

    expanded = mm.expand_macro("mode kerja", variables={"editor": "vscode"})
    assert expanded["matched"] is True
    assert expanded["steps"][0] == "buka vscode"

    executed = mm.execute_macro(
        "mode kerja",
        variables={"editor": "vscode"},
        step_executor=lambda step: f"ran:{step}",
    )
    assert executed["executed"] is True
    assert executed["step_count"] == 3
    assert executed["results"][0]["output"] == "ran:buka vscode"

    mm.toggle_macro(macro_id=created["id"], enabled=False)
    assert mm.expand_macro("mode kerja")["matched"] is False
    mm.toggle_macro(macro_id=created["id"], enabled=True)

    # Wire p4_handlers onto JsonRpcServer and run NDJSON requests
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "analytics.text_stats", "params": {"text": "hello world"}},
        {"jsonrpc": "2.0", "id": 2, "method": "analytics.json_format", "params": {"text": '{"x":1}'}},
        {"jsonrpc": "2.0", "id": 3, "method": "win.set_volume", "params": {"percent": 55}},
        {"jsonrpc": "2.0", "id": 4, "method": "macro.expand", "params": {"trigger_phrase": "mode kerja", "variables": {"editor": "cursor"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "macro.delete", "params": {"trigger_phrase": "mode kerja"}},
        {"jsonrpc": "2.0", "id": 6, "method": "shutdown", "params": {}},
    ]
    stdin_buf = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
    stdout_buf = io.StringIO()
    monkeypatch.setattr(sys, "stdin", stdin_buf)
    monkeypatch.setattr(sys, "stdout", stdout_buf)

    server = JsonRpcServer(worker_name="productivity")
    handles = register_handlers(server, paths, headless=True)
    try:
        server.serve_forever()
    finally:
        handles["win_controls"].stop()

    responses = [json.loads(line) for line in stdout_buf.getvalue().splitlines() if line.strip()]
    by_id = {r["id"]: r["result"] for r in responses}
    assert by_id[1]["words"] == 2
    assert by_id[2]["valid"] is True
    assert by_id[3]["volume_percent"] == 55
    assert by_id[4]["matched"] is True
    assert by_id[4]["steps"][0] == "buka cursor"
    assert by_id[5]["deleted"] is True
    assert by_id[6]["bye"] is True


def test_productivity_worker_subprocess_loads_p4_handlers(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["JARVIS_DATA_DIR"] = str(tmp_path)
    env["PYTHONPATH"] = str(repo_root)
    env["JARVIS_PRODUCTIVITY_HEADLESS"] = "1"
    env["JARVIS_CLIPBOARD_DISABLED"] = "1"

    proc = subprocess.Popen(
        [sys.executable, "-u", "-m", "workers.productivity.worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None

    def send(msg_id: int, method: str, params: dict | None = None) -> None:
        proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}) + "\n"
        )
        proc.stdin.flush()

    def recv(msg_id: int) -> dict:
        while True:
            raw = proc.stdout.readline()
            assert raw, f"Worker exited prematurely; stderr={proc.stderr.read() if proc.stderr else ''}"
            data = json.loads(raw)
            if data.get("id") == msg_id:
                return data

    try:
        send(1, "ping")
        assert recv(1)["result"]["status"] == "ok"

        send(2, "analytics.text_stats", {"text": "alpha beta gamma"})
        assert recv(2)["result"]["words"] == 3

        send(3, "macro.create", {"trigger_phrase": "pagi", "steps": ["buka browser"]})
        assert recv(3)["result"]["trigger_phrase"] == "pagi"

        send(4, "win.set_volume", {"percent": 40})
        assert recv(4)["result"]["volume_percent"] == 40

        send(5, "shutdown")
        assert recv(5)["result"]["bye"] is True
        proc.wait(timeout=3)
        assert proc.returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2)


def test_toggle_bluetooth_live_winrt_await_and_honest_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import base64
    import types

    mgr = WinControlsManager(tmp_path / "jarvis.db", headless=False)
    monkeypatch.setattr(sys, "platform", "win32")

    captured_scripts: list[str] = []

    def _fake_run_fail(cmd: list[str], **_kwargs: Any) -> Any:
        enc_idx = cmd.index("-EncodedCommand") + 1
        captured_scripts.append(base64.b64decode(cmd[enc_idx]).decode("utf-16-le"))
        return types.SimpleNamespace(returncode=1, stdout="", stderr="No Bluetooth radio found")

    monkeypatch.setattr(subprocess, "run", _fake_run_fail)
    fail_res = mgr.toggle_bluetooth(False)
    assert fail_res["ok"] is False
    assert fail_res["simulated"] is False
    assert fail_res["bluetooth_enabled"] is False
    assert "No Bluetooth radio found" in fail_res["error"]
    assert "WindowsRuntimeSystemExtensions" in captured_scripts[0]
    assert "GetRadiosAsync" in captured_scripts[0]
    assert "SetStateAsync" in captured_scripts[0]

    def _fake_run_ok(cmd: list[str], **_kwargs: Any) -> Any:
        return types.SimpleNamespace(returncode=0, stdout="ok\n", stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_run_ok)
    ok_res = mgr.toggle_bluetooth(True)
    assert ok_res == {"ok": True, "bluetooth_enabled": True, "simulated": False}
    mgr.stop()
