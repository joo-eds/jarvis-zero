"""Live NDJSON subprocess integration tests and zero-print AST audit for stt_parser worker."""

from __future__ import annotations

import ast
import base64
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

from workers.stt_parser.vad import SAMPLE_RATE


def _make_voiced_b64(duration_s: float = 0.6) -> str:
    n = int(duration_s * SAMPLE_RATE)
    t = np.arange(n, dtype=np.float32) / float(SAMPLE_RATE)
    pcm = (0.25 * (0.6 * np.sin(2 * np.pi * 210.0 * t) + 0.3 * np.sin(2 * np.pi * 525.0 * t))).astype(np.float32)
    return base64.b64encode(pcm.tobytes()).decode("ascii")


def test_zero_print_calls_in_stt_parser_package() -> None:
    pkg_dir = Path(__file__).resolve().parents[1] / "stt_parser"
    for py_file in pkg_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print":
                raise AssertionError(f"Prohibited print() call found in {py_file}:{node.lineno}")


def test_stt_parser_worker_ndjson_subprocess(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["JARVIS_DATA_DIR"] = str(tmp_path)
    env["PYTHONPATH"] = str(repo_root)
    env["JARVIS_AUDIO_HEADLESS"] = "1"
    env["JARVIS_TTS_HEADLESS"] = "1"

    proc = subprocess.Popen(
        [sys.executable, "-u", "-m", "workers.stt_parser.worker"],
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
        notifs: list[dict] = []
        while True:
            raw = proc.stdout.readline()
            assert raw, f"Worker exited early; stderr={proc.stderr.read() if proc.stderr else ''}"
            data = json.loads(raw)
            if "id" in data and data["id"] == target_id:
                return data, notifs
            notifs.append(data)

    try:
        # 1. ping
        send(1, "ping")
        r1, _ = recv_until_id(1)
        assert r1["result"]["status"] == "ok"
        assert r1["result"]["worker"] == "stt_parser"
        assert r1["result"]["intents_count"] >= 57

        # 2. start_listening -> feed_audio speech -> silence -> honest stt.error (model_not_ready, NO fake "cek status")
        send(2, "stt.start_listening", {"silence_timeout_s": 1.2, "model": "base"})
        r2, _ = recv_until_id(2)
        assert r2["result"]["listening"] is True
        assert r2["result"]["fallback"] == "stt.feed_audio"

        send(3, "stt.feed_audio", {"pcm_b64": _make_voiced_b64(0.9), "timestamp_s": 0.9})
        r3, n3 = recv_until_id(3)
        assert any(n["method"] == "vad.speech_start" for n in n3)
        assert r3["result"]["vad"]["state"] == "speech_active"

        silence_b64 = base64.b64encode(np.zeros(int(1.3 * SAMPLE_RATE), dtype=np.float32).tobytes()).decode("ascii")
        send(4, "stt.feed_audio", {"pcm_b64": silence_b64, "timestamp_s": 2.2})
        r4, n4 = recv_until_id(4)
        assert any(n["method"] == "vad.countdown" for n in n4)
        assert any(n["method"] == "stt.error" and n["params"].get("backend") == "model_not_ready" for n in n4)
        assert r4["result"]["final"]["dropped"] is True
        assert r4["result"]["final"]["text"] == ""
        assert r4["result"]["vad"]["state"] == "finalized"

        # 3. Short cough (<0.4s) triggers vad.no_speech
        send(5, "stt.start_listening", {"silence_timeout_s": 1.0})
        recv_until_id(5)
        send(6, "stt.feed_audio", {"pcm_b64": _make_voiced_b64(0.15)})
        recv_until_id(6)
        send(7, "stt.feed_audio", {"pcm_b64": silence_b64})
        r7, n7 = recv_until_id(7)
        assert r7["result"]["vad"]["state"] == "no_speech"
        assert any(n["method"] == "vad.no_speech" for n in n7)

        # 4. flush_now & cancel
        send(8, "stt.start_listening", {"silence_timeout_s": 2.0})
        recv_until_id(8)
        send(9, "stt.feed_audio", {"pcm_b64": _make_voiced_b64(0.6)})
        recv_until_id(9)
        send(10, "stt.flush_now")
        r10, n10 = recv_until_id(10)
        assert r10["result"]["vad"]["state"] == "finalized"
        assert any(n["method"] == "stt.error" and n["params"].get("backend") == "model_not_ready" for n in n10)

        send(11, "stt.start_listening")
        recv_until_id(11)
        send(12, "stt.cancel")
        r12, _ = recv_until_id(12)
        assert r12["result"]["cancelled"] is True
        assert r12["result"]["vad"]["state"] == "aborted"

        # 5. transcribe_wav
        wav_path = tmp_path / "cmd.wav"
        int16 = (np.sin(np.linspace(0, 100, 8000)) * 8000).astype(np.int16)
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(int16.tobytes())
        wav_path.with_suffix(".txt").write_text("buka pengaturan", encoding="utf-8")
        send(13, "stt.transcribe_wav", {"path": str(wav_path), "language": "id"})
        r13, _ = recv_until_id(13)
        assert r13["result"]["text"] == "buka pengaturan"

        # 6. inject_utterance
        send(14, "stt.inject_utterance", {"text": "catat belanja susu besok"})
        r14, n14 = recv_until_id(14)
        assert any(n["method"] == "stt.final" and n["params"]["text"] == "catat belanja susu besok" for n in n14)
        assert r14["result"]["parsed"]["steps"][0]["intent"] == "note_create"

        # 7. context.push, context.list, and parser.parse chained + anaphora
        send(15, "context.push", {"item_type": "screenshot", "title": "Shot 1", "path": "Vault/screenshots/s1.png"})
        r15, _ = recv_until_id(15)
        assert r15["result"]["count"] == 1

        send(16, "context.list")
        r16, _ = recv_until_id(16)
        assert r16["result"]["items"][0]["path"] == "Vault/screenshots/s1.png"

        send(17, "parser.parse", {"text": "baca teks dari screenshot barusan terus tutup"})
        r17, _ = recv_until_id(17)
        assert r17["result"]["chained"] is True
        assert len(r17["result"]["steps"]) == 2
        assert r17["result"]["steps"][0]["intent"] == "ocr_screen"
        assert r17["result"]["steps"][0]["slots"]["path"] == "Vault/screenshots/s1.png"
        assert r17["result"]["steps"][1]["intent"] == "dismiss"

        # 7b. Post-parse anaphora on note_delete, note_append, ask_file, autotype + tidurkan laptop + dev_run_script
        send(27, "context.push", {"item_type": "note", "title": "Catatan Deadline", "path": "Vault/notes/deadline.md", "text": "Kirim laporan jam 5"})
        recv_until_id(27)
        send(28, "parser.parse", {"text": "hapus catatan tadi"})
        r28, _ = recv_until_id(28)
        assert r28["result"]["steps"][0]["intent"] == "note_delete"
        assert r28["result"]["steps"][0]["slots"]["path"] == "Vault/notes/deadline.md"

        send(29, "parser.parse", {"text": "tambahkan ke catatan tadi soal deadline"})
        r29, _ = recv_until_id(29)
        assert r29["result"]["steps"][0]["intent"] == "note_append"
        assert r29["result"]["steps"][0]["slots"]["text"] == "soal deadline"
        assert r29["result"]["steps"][0]["slots"]["path"] == "Vault/notes/deadline.md"

        send(30, "parser.parse", {"text": "ringkas isi dokumen tadi"})
        r30, _ = recv_until_id(30)
        assert r30["result"]["steps"][0]["intent"] == "ask_file"
        assert r30["result"]["steps"][0]["slots"]["path"] == "Vault/notes/deadline.md"

        send(31, "parser.parse", {"text": "ketikkan yang tadi"})
        r31, _ = recv_until_id(31)
        assert r31["result"]["steps"][0]["intent"] == "autotype"
        assert r31["result"]["steps"][0]["slots"]["text"] == "Kirim laporan jam 5"
        assert r31["result"]["steps"][0]["missing_slots"] == []

        send(32, "parser.parse", {"text": "tidurkan laptop"})
        r32, _ = recv_until_id(32)
        assert r32["result"]["steps"][0]["intent"] == "win_control"

        send(33, "parser.parse", {"text": "run script scripts/verify.sh"})
        r33, _ = recv_until_id(33)
        assert r33["result"]["steps"][0]["intent"] == "dev_run_script"
        assert r33["result"]["steps"][0]["slots"]["path"] == "scripts/verify.sh"

        # 8. Disambiguation & multi-turn slot filling
        send(18, "parser.parse", {"text": "xyzzy blorp"})
        r18, _ = recv_until_id(18)
        assert r18["result"]["steps"][0]["disambiguate"] is True
        send(19, "parser.resolve_disambiguation", {"choice": 2})
        r19, _ = recv_until_id(19)
        assert r19["result"]["selected"]["intent"] == r18["result"]["steps"][0]["top_3"][1]["intent"]

        send(20, "parser.parse", {"text": "ingatkan aku"})
        r20, _ = recv_until_id(20)
        assert "due_at" in r20["result"]["steps"][0]["missing_slots"]
        send(21, "parser.fill_slot", {"intent": "reminder_create", "slot_name": "message", "value": "bayar internet"})
        r21, _ = recv_until_id(21)
        assert r21["result"]["missing_slots"] == ["due_at"]
        send(22, "parser.fill_slot", {"intent": "reminder_create", "slot_name": "due_at", "value": "besok jam 3 sore"})
        r22, _ = recv_until_id(22)
        assert r22["result"]["complete"] is True
        assert r22["result"]["slots"]["due_at"].endswith("T15:00:00Z")

        # 9. TTS speak, interrupt, set_muted (v2 defaults to silent-first, unmute explicitly to test speaking)
        send(229, "tts.set_muted", {"muted": False})
        recv_until_id(229)
        send(23, "tts.speak", {"text": "Siap tuan.", "sfx": "lock"})
        r23, n23 = recv_until_id(23)
        assert r23["result"]["spoken"] is True
        assert any(n["method"] == "tts.started" for n in n23)
        assert any(n["method"] == "tts.stopped" for n in n23)

        send(24, "tts.set_muted", {"muted": True})
        r24, _ = recv_until_id(24)
        assert r24["result"]["muted"] is True

        send(25, "tts.interrupt")
        r25, _ = recv_until_id(25)
        assert r25["result"]["interrupted"] is True

        # 10. shutdown
        send(26, "shutdown")
        r26, _ = recv_until_id(26)
        assert r26["result"]["bye"] is True
        proc.wait(timeout=5)
        assert proc.returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)
