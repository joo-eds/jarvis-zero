"""Gate 2 regression tests for dev_bridge.py HTTP/WS edge cases and Tauri/worker RPC contracts."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]


def _rpc_call(module: str, method: str, params: dict[str, Any], data_dir: Path) -> dict[str, Any]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["JARVIS_DATA_DIR"] = str(data_dir)
    env["JARVIS_AUDIO_HEADLESS"] = "1"
    env["JARVIS_PRODUCTIVITY_HEADLESS"] = "1"
    env["JARVIS_VISION_HEADLESS"] = "1"
    env["JARVIS_DISPATCHER_HEADLESS"] = "1"
    env["JARVIS_CLIPBOARD_DISABLED"] = "1"
    env["JARVIS_WEB_MONITOR_POLL"] = "0"

    proc = subprocess.Popen(
        [sys.executable, "-u", "-m", module],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=str(REPO_ROOT),
        env=env,
    )
    req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}) + "\n"
    shut = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "shutdown", "params": {}}) + "\n"
    out, _ = proc.communicate(req + shut, timeout=15)
    lines = [json.loads(line) for line in out.splitlines() if line.strip()]
    return lines[0]


def test_productivity_worker_exposes_vault_toggle_pin_for_tauri(tmp_path: Path) -> None:
    """jarvisBridge.toggleVaultPin() in Tauri mode invokes productivity::vault.toggle_pin."""
    from workers.common.db_schema import connect_jarvis_db, init_jarvis_db, utc_now_iso

    db_path = tmp_path / "data" / "jarvis.db"
    init_jarvis_db(db_path)
    conn = connect_jarvis_db(db_path)
    try:
        cur = conn.execute(
            "INSERT INTO file_index (title, file_path, category, size_bytes, pinned, indexed_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("Test Note", str(tmp_path / "Vault" / "notes" / "t.md"), "note", 10, 0, utc_now_iso()),
        )
        card_id = int(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()

    resp = _rpc_call("workers.productivity.worker", "vault.toggle_pin", {"id": card_id}, tmp_path)
    assert "error" not in resp, f"vault.toggle_pin failed: {resp}"
    assert resp["result"]["id"] == card_id
    assert resp["result"]["pinned"] is True


def test_dispatcher_worker_exposes_skills_rpcs_for_tauri(tmp_path: Path) -> None:
    """jarvisBridge listSkills/toggleSkill/runSkill in Tauri mode invoke dispatcher::skills.*."""
    listed = _rpc_call("workers.common.dispatcher_worker", "skills.list", {}, tmp_path)
    assert "error" not in listed, f"skills.list failed: {listed}"
    assert len(listed["result"]["skills"]) >= 2

    ran = _rpc_call(
        "workers.common.dispatcher_worker",
        "skills.run",
        {"skill_id": "quick_calc", "intent": "calc.eval", "params": {"expression": "2 + 3 * 4"}},
        tmp_path,
    )
    assert "error" not in ran, f"skills.run failed: {ran}"
    assert ran["result"]["result"]["value"] == 14.0


def test_dispatcher_routes_run_script_phrase_to_dev_run_script(tmp_path: Path) -> None:
    """DevTools Safe Script Runner confirms `run script <path>`, which must route to dev_run_script."""
    script_file = tmp_path / "Vault" / "hello.py"
    script_file.parent.mkdir(parents=True, exist_ok=True)
    script_file.write_text("print('ok')\n", encoding="utf-8")

    resp = _rpc_call(
        "workers.common.dispatcher_worker",
        "dispatcher.execute",
        {"command": f"run script {script_file}", "confirmed": True},
        tmp_path,
    )
    assert "error" not in resp
    assert resp["result"]["action"] == "dev_run_script"


def test_dev_bridge_edge_cases_settings_validation_and_sticky_string_id(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """PUT /api/settings rejects bad types with 4xx (not 500), and /api/vault/sticky accepts string id."""
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_BRIDGE_NO_AUTOSTART", "1")
    monkeypatch.setenv("JARVIS_BRIDGE_HEADLESS", "1")

    import importlib
    import scripts.dev_bridge as dev_bridge

    dev_bridge = importlib.reload(dev_bridge)

    with TestClient(dev_bridge.app, raise_server_exceptions=False) as client:
        # Invalid type in PUT /api/settings must return 400/422, never unhandled 500
        bad_settings = client.put("/api/settings", json={"sensitivity_multiplier": "not-a-number"})
        assert bad_settings.status_code in (400, 422), (
            f"Expected 400/422 on invalid settings type, got {bad_settings.status_code}: {bad_settings.text}"
        )

        # StickyCardData.id is typed as `string` in src/state/store.ts (e.g. "card-abc")
        sticky = client.post(
            "/api/vault/sticky",
            json={"id": "card-abc", "title": "Spec", "content": "Hello", "category": "note"},
        )
        assert sticky.status_code == 200, f"Expected 200 for string sticky id, got {sticky.status_code}: {sticky.text}"
