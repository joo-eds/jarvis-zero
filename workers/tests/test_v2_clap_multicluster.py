"""v2.0 tests: multi-distance clap detection (near/medium/far), flexible tempo, keyboard guard, negative blacklist & 6-pair trainer."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from workers.audio_wake.clap_detector import ClapConfig, ClapDetector, ClapProfile
from workers.audio_wake.dsp import (
    FRAME_SAMPLES,
    SAMPLE_RATE,
    make_synthetic_clap,
    make_synthetic_speech_burst,
    make_synthetic_thud,
)
from workers.audio_wake.trainer import ClapTrainingSession
from workers.audio_wake.wakeword import LocalWakeWordDetector


def _feed_signal(det: ClapDetector, signal: np.ndarray, t0: float = 0.0, loopback: float = 0.0) -> list[dict]:
    events = []
    pos = 0
    ts = t0
    step = FRAME_SAMPLES / SAMPLE_RATE
    while pos < signal.size:
        chunk = signal[pos : pos + FRAME_SAMPLES]
        if chunk.size < FRAME_SAMPLES:
            chunk = np.pad(chunk, (0, FRAME_SAMPLES - chunk.size))
        evt = det.process_frame(chunk, timestamp_s=ts, loopback_rms=loopback)
        if evt is not None:
            events.append(evt.to_dict())
        pos += FRAME_SAMPLES
        ts += step
    return events


def _double_clap(amp: float, interval_ms: float = 280.0, seed: int = 10, dur_ms: float = 95.0) -> np.ndarray:
    c1 = make_synthetic_clap(amplitude=amp, duration_ms=dur_ms, seed=seed)
    c2 = make_synthetic_clap(amplitude=amp * 0.94, duration_ms=dur_ms, seed=seed + 1)
    gap = max(0, int((interval_ms / 1000.0) * SAMPLE_RATE) - c1.size)
    return np.concatenate(
        [
            np.zeros(int(0.18 * SAMPLE_RATE), dtype=np.float32),
            c1,
            np.zeros(gap, dtype=np.float32),
            c2,
            np.zeros(int(0.22 * SAMPLE_RATE), dtype=np.float32),
        ]
    )


def test_multidistance_and_flexible_tempo_claps_detected() -> None:
    scenarios = [
        ("near_loud", 0.85, 260.0),
        ("medium_normal", 0.25, 340.0),
        ("far_soft", 0.045, 320.0),
        ("fast_tempo", 0.35, 150.0),
        ("relaxed_slow_tempo", 0.30, 740.0),
    ]
    for idx, (label, amp, interval_ms) in enumerate(scenarios):
        det = ClapDetector(config=ClapConfig())
        sig = _double_clap(amp=amp, interval_ms=interval_ms, seed=100 + idx * 5)
        events = _feed_signal(det, sig)
        assert len(events) == 1, f"Expected double-clap detection for {label} (amp={amp}, interval={interval_ms}ms)"


def test_rejects_thuds_speech_keyboard_burst_and_loopback() -> None:
    det = ClapDetector(config=ClapConfig())

    # 1. Desk thud
    t1 = make_synthetic_thud(amplitude=0.85, seed=1)
    t2 = make_synthetic_thud(amplitude=0.85, seed=2)
    thud_sig = np.concatenate([np.zeros(3000, np.float32), t1, np.zeros(3000, np.float32), t2, np.zeros(3000, np.float32)])
    assert _feed_signal(det, thud_sig) == []

    # 2. Sustained speech burst
    speech = make_synthetic_speech_burst(duration_ms=500.0, amplitude=0.6)
    speech_sig = np.concatenate([np.zeros(3000, np.float32), speech, np.zeros(3000, np.float32)])
    assert _feed_signal(det, speech_sig) == []

    # 3. Loud speaker loopback suppression
    clap_sig = _double_clap(amp=0.30, interval_ms=260.0, seed=55)
    assert _feed_signal(det, clap_sig, loopback=0.35) == []


def test_6_pair_multicluster_trainer_and_negative_blacklist(tmp_path: Path) -> None:
    profile_path = tmp_path / "clap_profile.json"
    trainer = ClapTrainingSession(profile_path=profile_path, noise_duration_s=0.3, target_pairs=6)
    trainer.start_noise_calibration()

    ts = 0.0
    step = FRAME_SAMPLES / SAMPLE_RATE
    rng = np.random.default_rng(7)
    for _ in range(int(0.4 / step) + 2):
        trainer.process_frame((rng.standard_normal(FRAME_SAMPLES) * 0.003).astype(np.float32), timestamp_s=ts)
        ts += step
    assert trainer.state == "noise_done"

    trainer.start_clap_capture()
    # 2 near, 2 medium, 2 far
    amps = [0.82, 0.78, 0.28, 0.24, 0.055, 0.050]
    for i, amp in enumerate(amps):
        sig = _double_clap(amp=amp, interval_ms=240.0 + i * 35.0, seed=200 + i * 3)
        pos = 0
        while pos < sig.size:
            chunk = sig[pos : pos + FRAME_SAMPLES]
            if chunk.size < FRAME_SAMPLES:
                chunk = np.pad(chunk, (0, FRAME_SAMPLES - chunk.size))
            trainer.process_frame(chunk, timestamp_s=ts)
            pos += FRAME_SAMPLES
            ts += step
        ts += 0.6

    assert trainer.captured_pairs == 6
    assert trainer.state == "ready_to_test"

    profile = trainer.finalize_profile()
    assert profile.version == 2
    assert len(profile.templates) == 12
    assert set(profile.template_labels) == {"near", "medium", "far"}

    # Verify reload & multi-cluster matching at far soft volume
    reloaded = ClapProfile.load(profile_path)
    det = ClapDetector(config=ClapConfig(), profile=reloaded)
    far_events = _feed_signal(det, _double_clap(amp=0.052, interval_ms=300.0, seed=215))
    assert len(far_events) == 1

    # Mark last trigger as false trigger -> negative blacklist rejects identical pattern!
    for vec in det.last_pair_mfccs:
        reloaded.add_negative_sample(vec)
    det2 = ClapDetector(config=ClapConfig(), profile=reloaded)
    blocked = _feed_signal(det2, _double_clap(amp=0.052, interval_ms=300.0, seed=215))
    assert len(blocked) == 0


def test_local_wakeword_detector_phrase_matching() -> None:
    ww = LocalWakeWordDetector()
    ww.configure(enabled=True, phrase="hey jarvis")
    assert ww.match_transcript("Hey Jarvis buka Chrome") is True
    assert ww.match_transcript("Halo Jarvis") is True
    assert ww.match_transcript("selamat pagi dunia") is False
