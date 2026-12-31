"""TDD tests for the 3-step guided ClapTrainingSession wizard."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from workers.audio_wake.dsp import (
    FRAME_SAMPLES,
    SAMPLE_RATE,
    make_synthetic_clap,
    make_synthetic_thud,
)
from workers.audio_wake.trainer import ClapTrainingSession


def _make_pair(interval_ms: float = 290.0, seed: int = 0) -> np.ndarray:
    c1 = make_synthetic_clap(amplitude=0.82, seed=seed * 2 + 1)
    c2 = make_synthetic_clap(amplitude=0.80, seed=seed * 2 + 2)
    gap = max(0, int((interval_ms / 1000.0) * SAMPLE_RATE) - len(c1))
    return np.concatenate(
        [
            np.zeros(int(0.12 * SAMPLE_RATE), dtype=np.float32),
            c1,
            np.zeros(gap, dtype=np.float32),
            c2,
            np.zeros(int(0.12 * SAMPLE_RATE), dtype=np.float32),
        ]
    )


def _feed(session: ClapTrainingSession, signal: np.ndarray, start_t: float) -> tuple[list[dict], float]:
    updates: list[dict] = []
    pos = 0
    t = start_t
    step = FRAME_SAMPLES / SAMPLE_RATE
    while pos + FRAME_SAMPLES <= len(signal):
        res = session.process_frame(signal[pos : pos + FRAME_SAMPLES], timestamp_s=t)
        if res is not None:
            updates.append(res)
        pos += FRAME_SAMPLES
        t += step
    return updates, t


def test_full_3_step_training_wizard_saves_profile_and_scores_live_test(tmp_path: Path) -> None:
    profile_path = tmp_path / "clap_profile.json"
    session = ClapTrainingSession(profile_path=profile_path, noise_duration_s=0.5, target_pairs=8)

    # Step 1: ambient noise calibration
    session.start_noise_calibration()
    rng = np.random.default_rng(5)
    ambient = (rng.standard_normal(int(0.7 * SAMPLE_RATE)) * 0.006).astype(np.float32)
    updates, t = _feed(session, ambient, start_t=0.0)
    assert session.state == "noise_done" or session.state == "capturing"
    assert any(u.get("phase") == "noise_complete" for u in updates)
    assert 0.003 <= session.ambient_rms <= 0.015

    # Step 2: 8 double-clap pairs, with 1 invalid slow pair rejected first
    session.start_clap_capture()
    assert session.state == "capturing"

    bad_updates, t = _feed(session, _make_pair(interval_ms=1050.0, seed=99), start_t=t + 0.5)
    assert session.captured_pairs == 0
    assert any(u.get("accepted") is False for u in bad_updates)

    for idx in range(8):
        _, t = _feed(session, _make_pair(interval_ms=260.0 + idx * 8.0, seed=idx + 1), start_t=t + 0.6)

    assert session.captured_pairs == 8
    assert session.state == "ready_to_test"

    # Finalize and persist profile
    profile = session.finalize_profile()
    assert profile_path.exists()
    assert 0.65 <= profile.similarity_threshold <= 0.92
    assert profile.samples_trained == 8

    # Step 3: live match test bench accepts valid clap, rejects desk thud
    session.start_live_test()
    good_res, t = _feed(session, _make_pair(interval_ms=280.0, seed=50), start_t=t + 2.0)
    match_events = [u for u in good_res if u.get("phase") == "live_test"]
    assert match_events and match_events[-1]["matched"] is True
    assert match_events[-1]["score_percent"] >= int(profile.similarity_threshold * 100)

    thud_pair = np.concatenate(
        [
            np.zeros(int(0.12 * SAMPLE_RATE), dtype=np.float32),
            make_synthetic_thud(seed=1),
            np.zeros(int(0.22 * SAMPLE_RATE), dtype=np.float32),
            make_synthetic_thud(seed=2),
            np.zeros(int(0.12 * SAMPLE_RATE), dtype=np.float32),
        ]
    )
    bad_res, _ = _feed(session, thud_pair, start_t=t + 2.0)
    assert not any(u.get("matched") is True for u in bad_res if u.get("phase") == "live_test")
