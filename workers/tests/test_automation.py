"""TDD tests for Phase 6 Automation & Focus Studio (triggers, focus, workspaces, DAG)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from workers.automation.dag import WorkflowEngine, validate_dag
from workers.automation.focus import FocusManager
from workers.automation.triggers import TriggerEngine
from workers.automation.workspaces import WorkspaceManager
from workers.common.db_schema import connect_jarvis_db


def test_trigger_engine_rules_and_cooldown(tmp_path: Path) -> None:
    db_path = tmp_path / "jarvis.db"
    fired_events: list[dict] = []
    engine = TriggerEngine(db_path=db_path, on_triggered=fired_events.append)

    engine.create_rule(
        name="high_cpu",
        trigger_type="cpu_gt",
        trigger_config={"threshold": 80},
        action={"type": "notify", "message": "CPU hot"},
        cooldown_s=60,
    )
    engine.create_rule(
        name="youtube_window",
        trigger_type="active_window",
        trigger_config={"title_contains": "YouTube"},
        action={"type": "focus_warn"},
        cooldown_s=30,
    )
    engine.create_rule(
        name="clipboard_url",
        trigger_type="clipboard_regex",
        trigger_config={"pattern": r"https://github\.com/"},
        action={"type": "suggest_clone"},
        cooldown_s=120,
    )
    engine.create_rule(
        name="morning_cron",
        trigger_type="schedule_cron",
        trigger_config={"cron": "30 9 * * *"},
        action={"type": "briefing"},
        cooldown_s=60,
    )

    state = {
        "cpu_percent": 92.5,
        "ram_percent": 50.0,
        "battery_percent": 80.0,
        "power_plugged": True,
        "active_window_title": "YouTube - Music",
        "active_window_process": "chrome.exe",
        "idle_seconds": 0.0,
        "clipboard_text": "https://github.com/example/repo",
    }

    evts1 = engine.evaluate_tick(os_state=state, now_iso="2026-06-01T09:30:00Z")
    names1 = {e["name"] for e in evts1}
    assert names1 == {"high_cpu", "youtube_window", "clipboard_url", "morning_cron"}

    # 10s later -> all 4 still inside cooldown
    evts2 = engine.evaluate_tick(os_state=state, now_iso="2026-06-01T09:30:10Z")
    assert evts2 == []

    # 35s later -> youtube_window (30s cooldown) fires again, others still on cooldown
    evts3 = engine.evaluate_tick(os_state=state, now_iso="2026-06-01T09:30:35Z")
    assert [e["name"] for e in evts3] == ["youtube_window"]

    # active_window supports 'pattern' alias & invalid regex never crashes evaluate_tick()
    engine.create_rule(
        name="vscode_pattern",
        trigger_type="active_window",
        trigger_config={"pattern": "vscode"},
        action={"type": "notify"},
        cooldown_s=10,
    )
    try:
        engine.create_rule(
            name="bad_regex_create",
            trigger_type="clipboard_regex",
            trigger_config={"pattern": "[unclosed"},
            action={"type": "notify"},
        )
        raise AssertionError("Expected ValueError on invalid regex in create_rule")
    except ValueError:
        pass

    conn = connect_jarvis_db(db_path)
    try:
        conn.execute(
            """
            INSERT INTO automation_rules (name, trigger_type, trigger_config_json, action_json, cooldown_s, enabled)
            VALUES ('legacy_bad_regex', 'clipboard_regex', '{"pattern": "[broken"}', '{}', 10, 1)
            """
        )
        conn.commit()
    finally:
        conn.close()

    evts4 = engine.evaluate_tick(
        os_state={**state, "active_window_title": "main.py - VSCode"},
        now_iso="2026-06-01T09:35:00Z",
    )
    assert "vscode_pattern" in {e["name"] for e in evts4}


def test_focus_pomodoro_state_machine_and_distractions(tmp_path: Path) -> None:
    db_path = tmp_path / "jarvis.db"
    ticks: list[dict] = []
    fm = FocusManager(db_path=db_path, on_tick=ticks.append)
    fm.cycles_before_long_break = 2

    s1 = fm.start(focus_min=1, break_min=1, long_break_min=2, blocked_apps=["discord", "youtube"])
    assert s1["state"] == "focus"
    assert s1["mute_non_critical_toasts"] is True

    # Tick 30s with blocked app -> distraction increments
    t_mid = fm.tick(elapsed_s=30, active_process="discord.exe", active_window_title="Discord")
    assert t_mid["distractions"] == 1
    assert t_mid["remaining_s"] == 30

    # Complete remaining 30s -> transitions to short_break
    t_end = fm.tick(elapsed_s=30)
    assert t_end["state"] == "short_break"
    assert t_end["completed_focus_cycles"] == 1

    # Complete short_break -> transitions back to focus
    t_back = fm.tick(elapsed_s=60)
    assert t_back["state"] == "focus"

    # Complete 2nd focus cycle -> transitions to long_break (cycles_before_long_break=2)
    t_long = fm.tick(elapsed_s=60)
    assert t_long["state"] == "long_break"
    assert t_long["completed_focus_cycles"] == 2

    stopped = fm.stop()
    assert stopped["state"] == "idle"
    sessions = fm.list_sessions()
    assert len(sessions) == 4


def test_workspace_capture_restore_and_url_safety(tmp_path: Path) -> None:
    db_path = tmp_path / "jarvis.db"
    launched: list[str] = []
    opened: list[str] = []
    wm = WorkspaceManager(
        db_path=db_path,
        app_launcher=lambda app: (launched.append(str(app["name"])) or True),
        url_opener=lambda url: (opened.append(url) or True),
    )

    snap = wm.capture(
        name="skripsi",
        apps=[{"name": "code.exe", "path": "C:/Program Files/VSCode/code.exe"}],
        urls=["https://scholar.google.com", "javascript:alert(1)", "file:///etc/passwd"],
    )
    assert snap["name"] == "skripsi"
    assert snap["urls"] == ["https://scholar.google.com"]

    res = wm.restore("skripsi", dry_run=False)
    assert res["restored"] is True
    assert launched == ["code.exe"]
    assert opened == ["https://scholar.google.com"]


def test_dag_cycle_detection_branching_interpolation_and_pruning(tmp_path: Path) -> None:
    db_path = tmp_path / "jarvis.db"
    notified: list[dict] = []
    engine = WorkflowEngine(
        db_path=db_path,
        command_executor=lambda cmd, params: {"result": f"ran:{cmd}:{params.get('msg', '')}"},
        on_notify=notified.append,
    )

    # Cycle must be rejected on save
    try:
        validate_dag(
            nodes=[{"id": "a", "type": "set_var"}, {"id": "b", "type": "notify"}],
            edges=[{"source": "a", "target": "b"}, {"source": "b", "target": "a"}],
        )
        raise AssertionError("Expected ValueError for cyclic workflow")
    except ValueError as exc:
        assert "cycle" in str(exc).lower()

    # Valid branching DAG with interpolation
    wf = engine.save(
        name="deploy_flow",
        nodes=[
            {"id": "n1", "type": "set_var", "config": {"key": "env", "value": "prod"}},
            {"id": "n2", "type": "command", "config": {"command": "check", "params": {"msg": "{{vars.env}}"}}},
            {"id": "n3", "type": "condition", "config": {"left": "{{prev.result}}", "op": "contains", "right": "prod"}},
            {"id": "n4_ok", "type": "notify", "config": {"message": "OK: {{vars.env}}"}},
            {"id": "n4_fail", "type": "notify", "config": {"message": "FAIL"}},
        ],
        edges=[
            {"source": "n1", "target": "n2"},
            {"source": "n2", "target": "n3"},
            {"source": "n3", "target": "n4_ok", "branch": "true"},
            {"source": "n3", "target": "n4_fail", "branch": "false"},
        ],
    )
    assert wf["name"] == "deploy_flow"

    run = engine.run(name="deploy_flow")
    assert run["status"] == "ok"
    assert len(notified) == 1
    assert notified[0]["message"] == "OK: prod"
    trace_map = {t["node_id"]: t for t in run["trace"]}
    assert trace_map["n4_ok"]["status"] == "ok"
    assert trace_map["n4_fail"]["status"] == "skipped"

    # Verify workflow_runs pruning cap (200)
    conn = connect_jarvis_db(db_path)
    try:
        for i in range(205):
            conn.execute(
                "INSERT INTO workflow_runs (workflow_id, status, trace_json, started_at) VALUES (?, ?, ?, ?)",
                (wf["id"], "ok", "[]", "2026-06-01T00:00:00Z"),
            )
        conn.commit()
    finally:
        conn.close()

    engine.run(name="deploy_flow")
    assert len(engine.list_runs(limit=300)) == 200


def test_automation_worker_subprocess_rpc(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["JARVIS_DATA_DIR"] = str(tmp_path)
    env["PYTHONPATH"] = str(repo_root)

    proc = subprocess.Popen(
        [sys.executable, "-u", "-m", "workers.automation.worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None

    def send(msg_id: int, method: str, params: dict | None = None) -> None:
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}) + "\n")
        proc.stdin.flush()

    def recv_until_id(target_id: int) -> tuple[dict, list[dict]]:
        notifs: list[dict] = []
        while True:
            raw = proc.stdout.readline()
            assert raw
            data = json.loads(raw)
            if data.get("id") == target_id:
                return data, notifs
            notifs.append(data)

    try:
        send(1, "ping")
        assert recv_until_id(1)[0]["result"]["worker"] == "automation"

        send(
            2,
            "automation.rule_create",
            {
                "name": "ram_alert",
                "trigger_type": "ram_gt",
                "trigger_config": {"threshold": 75},
                "action": {"notify": "RAM high"},
            },
        )
        assert recv_until_id(2)[0]["result"]["name"] == "ram_alert"

        send(3, "automation.evaluate_tick", {"os_state": {"ram_percent": 90.0}})
        r3, n3 = recv_until_id(3)
        assert r3["result"]["count"] == 1
        assert any(n.get("method") == "automation.triggered" for n in n3)

        send(4, "focus.start", {"focus_min": 1, "break_min": 1})
        r4, n4 = recv_until_id(4)
        assert r4["result"]["state"] == "focus"
        assert any(n.get("method") == "focus.tick" for n in n4)

        send(5, "focus.stop")
        assert recv_until_id(5)[0]["result"]["state"] == "idle"

        send(6, "shutdown")
        assert recv_until_id(6)[0]["result"]["bye"] is True
        proc.wait(timeout=5)
        assert proc.returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)
