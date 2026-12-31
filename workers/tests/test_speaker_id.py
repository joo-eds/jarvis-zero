"""TDD tests for Phase 7 Speaker ID & multi-gesture detection (triple_clap, snap_pair)."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

from workers.audio_wake.audio_io import AudioInputManager

from workers.audio_wake.clap_detector import ClapConfig, ClapDetector
from workers.audio_wake.dsp import FRAME_SAMPLES, SAMPLE_RATE, make_synthetic_clap
from workers.audio_wake.gestures import GestureConfig, GestureDetector, make_synthetic_snap
from workers.audio_wake.speaker_id import (
    SpeakerVerifier,
    extract_voiceprint,
    make_synthetic_voice,
)
from workers.common.db_schema import connect_jarvis_db


def test_speaker_enrollment_verification_and_impostor_rejection(tmp_path: Path) -> None:
    profile_path = tmp_path / "config" / "speaker_profile.json"
    db_path = tmp_path / "data" / "jarvis.db"
    verifier = SpeakerVerifier(profile_path=profile_path, db_path=db_path)

    # Enroll 4 samples of speaker A (low baritone voice, ~115 Hz, formant_shift=0.90)
    for i in range(4):
        sample = make_synthetic_voice(speaker_seed=10 + i, pitch_hz=115.0 + i * 2.0, formant_shift=0.90)
        res = verifier.enroll_sample(speaker_id="tony", samples=sample)
        assert res["enrolled_sample"] is True
        assert res["embedding_dim"] == 52

    prof = verifier.finalize(speaker_id="tony")
    assert prof.samples_count == 4
    assert 0.72 <= prof.threshold <= 0.93
    assert profile_path.is_file()

    # Verify SQLite persistence in speaker_profiles
    conn = connect_jarvis_db(db_path)
    try:
        row = conn.execute("SELECT * FROM speaker_profiles WHERE speaker_id = 'tony'").fetchone()
        assert row is not None
        assert int(row["samples_count"]) == 4
    finally:
        conn.close()

    # Matching speaker sample must verify
    genuine = make_synthetic_voice(speaker_seed=99, pitch_hz=117.0, formant_shift=0.91)
    ver_ok = verifier.verify(speaker_id="tony", samples=genuine)
    assert ver_ok["verified"] is True
    assert ver_ok["score"] >= ver_ok["threshold"]

    # Impostor voice (higher pitch + shifted formants) must be rejected
    impostor = make_synthetic_voice(speaker_seed=201, pitch_hz=255.0, formant_shift=1.45)
    ver_fail = verifier.verify(speaker_id="tony", samples=impostor)
    assert ver_fail["verified"] is False
    assert ver_fail["score"] < ver_fail["threshold"]

    # Reload from disk/DB in a fresh instance
    reloaded = SpeakerVerifier(profile_path=profile_path, db_path=db_path)
    status = reloaded.get_status("tony")
    assert status["enrolled"] is True
    assert reloaded.verify("tony", samples=genuine)["verified"] is True


def test_extract_voiceprint_rejects_silence_and_short_audio() -> None:
    try:
        extract_voiceprint(np.zeros(SAMPLE_RATE, dtype=np.float32))
        raise AssertionError("Expected ValueError on silent audio")
    except ValueError:
        pass

    try:
        extract_voiceprint(np.ones(100, dtype=np.float32))
        raise AssertionError("Expected ValueError on short audio")
    except ValueError:
        pass


def test_double_clap_latency_preserved_and_triple_clap_snap_pair_additive() -> None:
    detector = ClapDetector(config=ClapConfig())
    gestures = GestureDetector(config=GestureConfig(triple_clap_enabled=True, triple_clap_command="screenshot"))

    c1 = make_synthetic_clap(seed=1)
    c2 = make_synthetic_clap(seed=2)
    c3 = make_synthetic_clap(seed=3)
    gap = max(0, int(0.24 * SAMPLE_RATE) - len(c1))
    signal = np.concatenate(
        [
            np.zeros(int(0.14 * SAMPLE_RATE), dtype=np.float32),
            c1,
            np.zeros(gap, dtype=np.float32),
            c2,
            np.zeros(gap, dtype=np.float32),
            c3,
            np.zeros(int(0.16 * SAMPLE_RATE), dtype=np.float32),
        ]
    )

    clap_events = []
    gesture_events = []
    pos = 0
    t = 0.0
    step_s = FRAME_SAMPLES / SAMPLE_RATE
    clap2_peak_approx_s = 0.14 + 0.24
    while pos + FRAME_SAMPLES <= len(signal):
        frame = signal[pos : pos + FRAME_SAMPLES]
        ce = detector.process_frame(frame, timestamp_s=t)
        if ce is not None:
            clap_events.append((t, ce))
            gestures.notify_double_clap(ce.timestamp_s - ce.interval_ms / 1000.0, ce.timestamp_s)
        ge = gestures.process_frame(frame, timestamp_s=t, ambient_rms=detector.noise_floor.ambient_rms)
        if ge is not None:
            gesture_events.append(ge)
        pos += FRAME_SAMPLES
        t += step_s

    assert len(clap_events) == 1
    emit_t, ce = clap_events[0]
    # clap.detected must emit <150 ms after clap 2 onset/decay
    assert (emit_t - clap2_peak_approx_s) * 1000.0 < 150.0
    assert any(g.gesture == "triple_clap" and g.command == "screenshot" for g in gesture_events)

    # Snap pair test
    s1 = make_synthetic_snap(seed=11)
    s2 = make_synthetic_snap(seed=12)
    sgap = max(0, int(0.26 * SAMPLE_RATE) - len(s1))
    snap_sig = np.concatenate(
        [
            np.zeros(int(0.14 * SAMPLE_RATE), dtype=np.float32),
            s1,
            np.zeros(sgap, dtype=np.float32),
            s2,
            np.zeros(int(0.16 * SAMPLE_RATE), dtype=np.float32),
        ]
    )
    snap_events = []
    pos = 0
    t = 5.0
    while pos + FRAME_SAMPLES <= len(snap_sig):
        frame = snap_sig[pos : pos + FRAME_SAMPLES]
        ge = gestures.process_frame(frame, timestamp_s=t, ambient_rms=0.005)
        if ge is not None:
            snap_events.append(ge)
        pos += FRAME_SAMPLES
        t += step_s
    assert any(g.gesture == "snap_pair" for g in snap_events)


def test_audio_wake_subprocess_speaker_and_gestures_preserve_clap_detected(tmp_path: Path) -> None:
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
        # 1. Double clap still emits clap.detected immediately
        send(1, "audio.inject_test_double_clap", {"interval_ms": 260})
        r1, n1 = recv_until_id(1)
        assert r1["result"]["triggered"] is True
        assert any(n.get("method") == "clap.detected" for n in n1)

        # 2. Triple clap emits both clap.detected AND gesture.detected
        send(2, "gesture.configure", {"triple_clap_enabled": True, "triple_clap_command": "focus_mode"})
        r2, _ = recv_until_id(2)
        assert r2["result"]["triple_clap_command"] == "focus_mode"

        send(3, "audio.inject_test_triple_clap", {"interval_ms": 240})
        r3, n3 = recv_until_id(3)
        assert any(n.get("method") == "clap.detected" for n in n3)
        assert any(
            n.get("method") == "gesture.detected" and n["params"]["gesture"] == "triple_clap"
            for n in n3
        )

        # 3. Speaker enroll + finalize + verify via b64
        v1 = make_synthetic_voice(speaker_seed=1, pitch_hz=120.0, formant_shift=0.95)
        b64_v1 = base64.b64encode(v1.tobytes()).decode("ascii")
        send(4, "speaker.enroll_sample", {"speaker_id": "owner", "samples_b64": b64_v1})
        assert recv_until_id(4)[0]["result"]["samples_count"] == 1

        v2 = make_synthetic_voice(speaker_seed=2, pitch_hz=122.0, formant_shift=0.95)
        b64_v2 = base64.b64encode(v2.tobytes()).decode("ascii")
        send(5, "speaker.enroll_sample", {"speaker_id": "owner", "samples_b64": b64_v2})
        assert recv_until_id(5)[0]["result"]["samples_count"] == 2

        send(6, "speaker.finalize", {"speaker_id": "owner"})
        assert recv_until_id(6)[0]["result"]["status"]["enrolled"] is True

        send(7, "speaker.verify", {"speaker_id": "owner", "samples_b64": b64_v1})
        assert recv_until_id(7)[0]["result"]["verified"] is True

        imp = make_synthetic_voice(speaker_seed=50, pitch_hz=260.0, formant_shift=1.5)
        send(8, "speaker.verify", {"speaker_id": "owner", "samples_b64": base64.b64encode(imp.tobytes()).decode("ascii")})
        assert recv_until_id(8)[0]["result"]["verified"] is False

        send(9, "shutdown")
        assert recv_until_id(9)[0]["result"]["bye"] is True
        proc.wait(timeout=5)
        assert proc.returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)


def test_audio_input_manager_stop_completes_within_100ms() -> None:
    mgr = AudioInputManager(on_frame=lambda *_args: None)
    # Simulate a thread waiting on _stop_event (like _run_mic_loop backoff)
    t = threading.Thread(target=lambda: mgr._stop_event.wait(2.0), daemon=True)
    t.start()
    mgr._thread = t

    t0 = time.monotonic()
    mgr.stop()
    elapsed = time.monotonic() - t0
    assert elapsed <= 0.15
    assert not t.is_alive()
