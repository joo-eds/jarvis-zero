"""TDD tests for NDJSON JSON-RPC framing and live audio_wake worker subprocess."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from workers.common.rpc import RpcError, parse_request_line, make_notification, make_response


def test_parse_request_and_response_framing() -> None:
    req = parse_request_line('{"jsonrpc":"2.0","id":7,"method":"ping","params":{}}')
    assert req.id == 7
    assert req.method == "ping"
    assert req.params == {}

    resp = json.loads(make_response(7, {"ok": True}))
    assert resp == {"jsonrpc": "2.0", "id": 7, "result": {"ok": True}}

    notif = json.loads(make_notification("clap.detected", {"confidence": 0.92}))
    assert notif == {"jsonrpc": "2.0", "method": "clap.detected", "params": {"confidence": 0.92}}

    try:
        parse_request_line("{not json")
        raise AssertionError("Expected RpcError")
    except RpcError as exc:
        assert exc.code == -32700


def test_worker_subprocess_handles_rpc_double_clap_and_clean_stdout(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["JARVIS_DATA_DIR"] = str(tmp_path)
    env["PYTHONPATH"] = str(repo_root)
    env["JARVIS_AUDIO_HEADLESS"] = "1"

    proc = subprocess.Popen(
        [sys.executable, "-u", "-m", "workers.audio_wake.worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None

    def send(msg_id: int, method: str, params: dict | None = None) -> None:
        line = json.dumps({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}})
        proc.stdin.write(line + "\n")
        proc.stdin.flush()

    def recv_until_id(target_id: int) -> tuple[dict, list[dict]]:
        notifications: list[dict] = []
        while True:
            raw = proc.stdout.readline()
            assert raw, f"Worker exited early; stderr={proc.stderr.read() if proc.stderr else ''}"
            data = json.loads(raw)
            if "id" in data and data["id"] == target_id:
                return data, notifications
            notifications.append(data)

    try:
        send(1, "ping")
        ping_resp, _ = recv_until_id(1)
        assert ping_resp["result"]["worker"] == "audio_wake"
        assert ping_resp["result"]["status"] == "ok"

        send(2, "audio.get_status")
        status_resp, _ = recv_until_id(2)
        assert "mic_muted" in status_resp["result"]
        assert "profile_loaded" in status_resp["result"]

        send(3, "audio.set_fft_streaming", {"enabled": True})
        fft_resp, _ = recv_until_id(3)
        assert fft_resp["result"]["fft_streaming"] is True

        send(4, "audio.inject_test_double_clap", {"interval_ms": 280})
        clap_resp, notifs = recv_until_id(4)
        assert clap_resp["result"]["injected"] is True
        assert any(n.get("method") == "clap.detected" for n in notifs) or clap_resp["result"]["triggered"] is True

        send(5, "trainer.start", {"noise_duration_s": 0.4, "target_pairs": 8})
        tr_resp, _ = recv_until_id(5)
        assert tr_resp["result"]["state"] == "calibrating_noise"

        send(6, "trainer.cancel")
        cancel_resp, _ = recv_until_id(6)
        assert cancel_resp["result"]["state"] == "idle"

        send(7, "shutdown")
        shut_resp, _ = recv_until_id(7)
        assert shut_resp["result"]["bye"] is True
        proc.wait(timeout=5)
        assert proc.returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)
