"""TDD tests for hybrid double-clap detector and clap_profile.json persistence."""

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


def _feed_signal(
    detector: ClapDetector,
    signal: np.ndarray,
    start_time_s: float = 0.0,
    loopback_rms: float = 0.0,
) -> list[dict]:
    events: list[dict] = []
    pos = 0
    t = start_time_s
    step_s = FRAME_SAMPLES / SAMPLE_RATE
    while pos + FRAME_SAMPLES <= len(signal):
        frame = signal[pos : pos + FRAME_SAMPLES]
        evt = detector.process_frame(frame, timestamp_s=t, loopback_rms=loopback_rms)
        if evt is not None:
            events.append(evt.to_dict())
        pos += FRAME_SAMPLES
        t += step_s
    return events


def _build_double_clap(
    interval_ms: float = 280.0,
    amplitude: float = 0.85,
    lead_ms: float = 150.0,
    tail_ms: float = 150.0,
    seed1: int = 10,
    seed2: int = 11,
) -> np.ndarray:
    c1 = make_synthetic_clap(amplitude=amplitude, seed=seed1)
    c2 = make_synthetic_clap(amplitude=amplitude, seed=seed2)
    gap_samples = max(0, int((interval_ms / 1000.0) * SAMPLE_RATE) - len(c1))
    return np.concatenate(
        [
            np.zeros(int((lead_ms / 1000.0) * SAMPLE_RATE), dtype=np.float32),
            c1,
            np.zeros(gap_samples, dtype=np.float32),
            c2,
            np.zeros(int((tail_ms / 1000.0) * SAMPLE_RATE), dtype=np.float32),
        ]
    )


def test_valid_double_clap_triggers_detection() -> None:
    detector = ClapDetector(config=ClapConfig())
    stream = _build_double_clap(interval_ms=280.0)

    events = _feed_signal(detector, stream)

    assert len(events) == 1
    evt = events[0]
    assert 0.5 <= evt["confidence"] <= 1.0
    assert 150.0 <= evt["interval_ms"] <= 650.0
    assert evt["band_ratio_1k_4k"] >= 0.45
    assert evt["peak_db"] > -12.0


def test_double_clap_too_fast_or_too_slow_ignored() -> None:
    detector = ClapDetector(config=ClapConfig())

    too_fast = _build_double_clap(interval_ms=95.0)
    assert _feed_signal(detector, too_fast, start_time_s=0.0) == []

    too_slow = _build_double_clap(interval_ms=1050.0)
    assert _feed_signal(detector, too_slow, start_time_s=5.0) == []


def test_cooldown_blocks_second_trigger_within_1500ms_and_recovers() -> None:
    detector = ClapDetector(config=ClapConfig(cooldown_ms=1500.0))

    pair = _build_double_clap(interval_ms=280.0)
    first = _feed_signal(detector, pair, start_time_s=0.0)
    assert len(first) == 1

    # 800 ms after first pair starts -> still inside 1500 ms cooldown.
    blocked = _feed_signal(detector, pair, start_time_s=0.8)
    assert blocked == []

    # 2500 ms later -> cooldown expired, should trigger cleanly.
    second = _feed_signal(detector, pair, start_time_s=3.3)
    assert len(second) == 1


def test_loopback_suppression_blocks_false_trigger_when_speakers_loud() -> None:
    detector = ClapDetector(config=ClapConfig(loopback_suppression=True))
    pair = _build_double_clap(interval_ms=280.0, amplitude=0.65)

    # Loud speaker output relative to mic energy suppresses trigger.
    events = _feed_signal(detector, pair, loopback_rms=0.45)
    assert events == []

    # Quiet speakers allow trigger normally.
    events_ok = _feed_signal(detector, pair, start_time_s=4.0, loopback_rms=0.002)
    assert len(events_ok) == 1


def test_desk_thuds_and_sustained_speech_never_trigger() -> None:
    detector = ClapDetector(config=ClapConfig())
    t1 = make_synthetic_thud(seed=1)
    t2 = make_synthetic_thud(seed=2)
    thud_pair = np.concatenate(
        [
            np.zeros(int(0.15 * SAMPLE_RATE), dtype=np.float32),
            t1,
            np.zeros(int(0.20 * SAMPLE_RATE), dtype=np.float32),
            t2,
            np.zeros(int(0.15 * SAMPLE_RATE), dtype=np.float32),
        ]
    )
    assert _feed_signal(detector, thud_pair, start_time_s=0.0) == []

    speech = make_synthetic_speech_burst(duration_ms=450.0, amplitude=0.65)
    assert _feed_signal(detector, speech, start_time_s=4.0) == []


def test_profile_matching_and_json_roundtrip(tmp_path: Path) -> None:
    from workers.audio_wake.dsp import extract_clap_features

    clap_win = np.concatenate(
        [
            np.zeros(int(0.08 * SAMPLE_RATE), dtype=np.float32),
            make_synthetic_clap(seed=99),
            np.zeros(int(0.05 * SAMPLE_RATE), dtype=np.float32),
        ]
    )
    feats = extract_clap_features(clap_win)

    profile = ClapProfile(
        mfcc_centroid=feats.mfcc.tolist(),
        mean_band_ratio=feats.band_ratio_1k_4k,
        mean_interval_ms=280.0,
        mean_peak_db=feats.peak_db,
        ambient_rms=0.005,
        noise_floor_db=-46.0,
        similarity_threshold=0.80,
        samples_trained=8,
    )
    profile_path = tmp_path / "clap_profile.json"
    profile.save(profile_path)
    loaded = ClapProfile.load(profile_path)

    assert loaded.samples_trained == 8
    assert loaded.similarity_threshold == 0.80
    assert len(loaded.mfcc_centroid) == 13

    # Matching clap accepted.
    detector = ClapDetector(config=ClapConfig(), profile=loaded)
    assert len(_feed_signal(detector, _build_double_clap(interval_ms=280.0, seed1=100, seed2=101))) == 1

    # Incompatible profile vector rejected.
    alien_vec = np.zeros(13, dtype=np.float32)
    alien_vec[12] = -1.0
    strict_profile = ClapProfile(
        mfcc_centroid=alien_vec.tolist(),
        mean_band_ratio=0.70,
        mean_interval_ms=280.0,
        mean_peak_db=-3.0,
        ambient_rms=0.005,
        noise_floor_db=-46.0,
        similarity_threshold=0.80,
        samples_trained=8,
    )
    strict_detector = ClapDetector(config=ClapConfig(), profile=strict_profile)
    assert _feed_signal(strict_detector, _build_double_clap(interval_ms=280.0), start_time_s=4.0) == []


def test_rapid_continuous_applause_fails_quietness_guard() -> None:
    detector = ClapDetector(config=ClapConfig())
    # Continuous high energy noise simulates applause/music bed.
    rng = np.random.default_rng(7)
    applause = (rng.standard_normal(int(1.2 * SAMPLE_RATE)) * 0.30).astype(np.float32)
    assert _feed_signal(detector, applause, start_time_s=0.0) == []
