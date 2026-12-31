"""TDD tests for pure NumPy DSP, MFCC, FFT bands, and AdaptiveNoiseFloor."""

from __future__ import annotations

import numpy as np
import pytest

from workers.audio_wake.dsp import (
    SAMPLE_RATE,
    AdaptiveNoiseFloor,
    compute_fft_bands,
    extract_clap_features,
    make_synthetic_clap,
    make_synthetic_speech_burst,
    make_synthetic_thud,
)


def test_realistic_clap_passes_dsp_feature_expectations() -> None:
    clap = make_synthetic_clap(sample_rate=SAMPLE_RATE, amplitude=0.85, seed=42)
    # Pad with 120 ms quiet lead-in so pre-onset energy stays low.
    lead = np.zeros(int(0.12 * SAMPLE_RATE), dtype=np.float32)
    tail = np.zeros(int(0.08 * SAMPLE_RATE), dtype=np.float32)
    window = np.concatenate([lead, clap, tail])

    feats = extract_clap_features(window, sample_rate=SAMPLE_RATE)

    assert feats.rms > 0.05
    assert feats.peak_db > -6.0
    assert feats.band_ratio_1k_4k >= 0.45
    assert 15.0 <= feats.duration_ms <= 140.0
    assert feats.pre_onset_ratio < 0.20
    assert feats.mfcc.shape == (13,)
    assert np.isclose(np.linalg.norm(feats.mfcc), 1.0, atol=1e-4)
    assert feats.passes_basic_gate(ambient_rms=0.005)


def test_desk_thud_rejected_by_band_ratio_gate() -> None:
    thud = make_synthetic_thud(sample_rate=SAMPLE_RATE, amplitude=0.90, seed=7)
    lead = np.zeros(int(0.12 * SAMPLE_RATE), dtype=np.float32)
    window = np.concatenate([lead, thud, np.zeros(int(0.08 * SAMPLE_RATE), dtype=np.float32)])

    feats = extract_clap_features(window, sample_rate=SAMPLE_RATE)

    assert feats.band_ratio_1k_4k < 0.25
    assert not feats.passes_basic_gate(ambient_rms=0.005)


def test_sustained_speech_or_tone_rejected_by_duration_and_pre_onset() -> None:
    burst = make_synthetic_speech_burst(sample_rate=SAMPLE_RATE, duration_ms=420.0, amplitude=0.55)
    feats = extract_clap_features(burst, sample_rate=SAMPLE_RATE)

    assert feats.duration_ms > 180.0
    assert not feats.passes_basic_gate(ambient_rms=0.005)


def test_silence_rejected_by_rms_gate() -> None:
    silence = np.zeros(int(0.25 * SAMPLE_RATE), dtype=np.float32)
    feats = extract_clap_features(silence, sample_rate=SAMPLE_RATE)

    assert feats.rms == 0.0
    assert feats.peak_db <= -90.0
    assert not feats.passes_basic_gate(ambient_rms=0.005)


def test_white_noise_burst_with_high_pre_onset_rejected() -> None:
    rng = np.random.default_rng(123)
    noise = (rng.standard_normal(int(0.30 * SAMPLE_RATE)) * 0.25).astype(np.float32)
    feats = extract_clap_features(noise, sample_rate=SAMPLE_RATE)

    assert feats.pre_onset_ratio > 0.35
    assert not feats.passes_basic_gate(ambient_rms=0.005)


def test_mfcc_similarity_distinguishes_clap_from_thud() -> None:
    lead = np.zeros(int(0.08 * SAMPLE_RATE), dtype=np.float32)
    tail = np.zeros(int(0.05 * SAMPLE_RATE), dtype=np.float32)
    c1 = extract_clap_features(np.concatenate([lead, make_synthetic_clap(seed=1), tail]))
    c2 = extract_clap_features(np.concatenate([lead, make_synthetic_clap(seed=2), tail]))
    thud = extract_clap_features(np.concatenate([lead, make_synthetic_thud(seed=3), tail]))

    sim_same = float(np.dot(c1.mfcc, c2.mfcc))
    sim_diff = float(np.dot(c1.mfcc, thud.mfcc))

    assert sim_same > 0.85
    assert sim_same > sim_diff + 0.25


def test_adaptive_noise_floor_tracks_room_and_resists_impulse_spikes() -> None:
    nf = AdaptiveNoiseFloor(initial_rms=0.005)
    for _ in range(30):
        nf.update(0.010)
    assert 0.0085 <= nf.ambient_rms <= 0.012

    baseline = nf.ambient_rms
    # Simulate sudden brief loud clap frame; noise floor must NOT skyrocket.
    nf.update(0.45)
    nf.update(0.30)
    assert nf.ambient_rms < baseline * 1.35


def test_compute_fft_bands_returns_32_normalized_values() -> None:
    clap = make_synthetic_clap(seed=5)
    bands = compute_fft_bands(clap, num_bands=32)

    assert len(bands) == 32
    assert all(0.0 <= b <= 1.0 for b in bands)
    assert max(bands) > 0.1

    silent_bands = compute_fft_bands(np.zeros(512, dtype=np.float32), num_bands=32)
    assert len(silent_bands) == 32
    assert max(silent_bands) == pytest.approx(0.0, abs=1e-6)
