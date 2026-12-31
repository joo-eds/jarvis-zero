"""Additive multi-gesture acoustic detector (triple_clap & snap_pair) for audio_wake."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from workers.audio_wake.dsp import (
    FRAME_SAMPLES,
    N_FFT,
    SAMPLE_RATE,
    extract_clap_features,
    rms_energy,
)


def make_synthetic_snap(
    sample_rate: int = SAMPLE_RATE,
    amplitude: float = 0.85,
    duration_ms: float = 55.0,
    seed: int = 0,
) -> np.ndarray:
    """Generate a high-frequency finger snap impulse concentrated in 2.5-6.0 kHz."""
    rng = np.random.default_rng(seed)
    n = int(sample_rate * duration_ms / 1000.0)
    t = np.arange(n, dtype=np.float64) / sample_rate
    attack = np.minimum(1.0, t / 0.0008)
    env = attack * np.exp(-t / 0.009)
    raw = rng.standard_normal(n)

    spec = np.fft.rfft(raw)
    freqs = np.fft.rfftfreq(n, d=1.0 / sample_rate)
    band_gain = np.where((freqs >= 2400.0) & (freqs <= 6200.0), 1.0, 0.04)
    shaped = np.fft.irfft(spec * band_gain, n=n) * env
    peak = float(np.max(np.abs(shaped)))
    if peak > 1e-9:
        shaped = shaped / peak * amplitude
    return shaped.astype(np.float32)


@dataclass
class GestureConfig:
    triple_clap_enabled: bool = True
    triple_clap_command: str = "screenshot"
    triple_clap_window_ms: float = 900.0
    snap_pair_enabled: bool = True
    snap_pair_command: str = "toggle_focus"
    snap_min_interval_ms: float = 150.0
    snap_max_interval_ms: float = 650.0
    cooldown_ms: float = 1200.0


@dataclass(frozen=True)
class GestureEvent:
    gesture: str
    confidence: float
    command: str
    timestamp_s: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "gesture": self.gesture,
            "confidence": round(self.confidence, 4),
            "command": self.command,
            "timestamp_s": round(self.timestamp_s, 4),
        }


def _compute_snap_ratio(window: np.ndarray, sample_rate: int = SAMPLE_RATE) -> tuple[float, float]:
    """Return (ratio_2k_6k, spectral_centroid_hz) around the impulse peak."""
    arr = np.asarray(window, dtype=np.float64).ravel()
    if arr.size == 0:
        return 0.0, 0.0
    arr = arr - np.mean(arr)
    peak_idx = int(np.argmax(np.abs(arr)))
    half_pre = int(0.006 * sample_rate)
    start = max(0, peak_idx - half_pre)
    seg_data = arr[start : min(arr.size, start + N_FFT)]
    spec_seg = np.zeros(N_FFT, dtype=np.float64)
    spec_seg[: seg_data.size] = seg_data
    spec_seg *= np.hanning(N_FFT)

    spectrum = np.fft.rfft(spec_seg)
    power = (spectrum.real * spectrum.real + spectrum.imag * spectrum.imag) + 1e-12
    freqs = np.fft.rfftfreq(N_FFT, d=1.0 / sample_rate)
    total_mask = (freqs >= 80.0) & (freqs <= min(8000.0, sample_rate / 2.0))
    snap_mask = (freqs >= 2200.0) & (freqs <= min(6500.0, sample_rate / 2.0))
    total_e = float(np.sum(power[total_mask]))
    snap_e = float(np.sum(power[snap_mask]))
    if total_e <= 1e-12:
        return 0.0, 0.0
    centroid = float(np.sum(freqs[total_mask] * power[total_mask]) / total_e)
    return snap_e / total_e, centroid


class GestureDetector:
    """Strictly additive gesture detector that never suppresses or delays clap.detected."""

    def __init__(
        self,
        config: GestureConfig | None = None,
        sample_rate: int = SAMPLE_RATE,
        frame_samples: int = FRAME_SAMPLES,
    ) -> None:
        self.config = config or GestureConfig()
        self.sample_rate = sample_rate
        self.frame_samples = frame_samples

        self._ring = np.zeros(max(int(0.28 * sample_rate), frame_samples * 10), dtype=np.float32)
        self._post_frames_target = max(4, int(round((0.100 * sample_rate) / frame_samples)))
        self._capture_onset_s: float | None = None
        self._capture_frames: int = 0
        self._capture_loopback: float = 0.0

        # Triple-clap watch window armed after ClapDetector emits double_clap
        self._pending_clap1_s: float | None = None
        self._pending_clap2_s: float | None = None
        self._triple_cooldown_until_s: float = -10.0

        # Snap-pair state
        self._first_snap_s: float | None = None
        self._first_snap_ratio: float = 0.0
        self._snap_cooldown_until_s: float = -10.0
        self._last_impulse_s: float = -10.0

    def notify_double_clap(self, clap1_ts: float, clap2_ts: float) -> None:
        """Arm the triple-clap watch window right after double_clap fires."""
        if not self.config.triple_clap_enabled:
            return
        self._pending_clap1_s = clap1_ts
        self._pending_clap2_s = clap2_ts

    def process_frame(
        self,
        frame: np.ndarray,
        timestamp_s: float,
        ambient_rms: float = 0.005,
        loopback_rms: float = 0.0,
        loopback_suppression: bool = True,
    ) -> GestureEvent | None:
        arr = np.asarray(frame, dtype=np.float32).ravel()
        if arr.size == 0:
            return None

        n = min(arr.size, self._ring.size)
        self._ring = np.roll(self._ring, -n)
        self._ring[-n:] = arr[-n:]

        # Expire pending triple-clap watch window after max_window_ms from clap 1.
        if self._pending_clap1_s is not None:
            if (timestamp_s - self._pending_clap1_s) * 1000.0 > self.config.triple_clap_window_ms + 110.0:
                self._pending_clap1_s = None
                self._pending_clap2_s = None

        # Expire pending first snap
        if self._first_snap_s is not None:
            if (timestamp_s - self._first_snap_s) * 1000.0 > self.config.snap_max_interval_ms + 120.0:
                self._first_snap_s = None

        frame_peak = float(np.max(np.abs(arr)))
        onset_thresh = max(0.08, ambient_rms * 4.0)

        if self._capture_onset_s is None:
            if frame_peak >= onset_thresh and (timestamp_s - self._last_impulse_s) >= 0.11:
                self._capture_onset_s = timestamp_s
                self._capture_frames = 1
                self._capture_loopback = loopback_rms
            return None

        self._capture_frames += 1
        self._capture_loopback = max(self._capture_loopback, loopback_rms)
        if self._capture_frames < self._post_frames_target:
            return None

        onset_s = self._capture_onset_s
        max_lb = self._capture_loopback
        self._capture_onset_s = None
        self._capture_frames = 0
        self._capture_loopback = 0.0

        window = self._ring.copy()
        feats = extract_clap_features(window, sample_rate=self.sample_rate)
        if loopback_suppression and max_lb > 0.04:
            if (feats.rms / max(max_lb, 1e-6)) < 2.0:
                return None

        if feats.duration_ms < 6.0 or feats.duration_ms > 175.0 or feats.pre_onset_ratio > 0.34:
            return None

        snap_ratio, centroid_hz = _compute_snap_ratio(window, sample_rate=self.sample_rate)
        is_clap_like = feats.band_ratio_1k_4k >= 0.35 and feats.peak >= onset_thresh
        is_snap_like = snap_ratio >= 0.52 and centroid_hz >= 2200.0 and feats.duration_ms <= 125.0 and feats.peak >= onset_thresh

        if not (is_clap_like or is_snap_like):
            return None

        self._last_impulse_s = onset_s

        # 1. Check triple_clap completion first if armed
        if (
            self.config.triple_clap_enabled
            and is_clap_like
            and self._pending_clap1_s is not None
            and self._pending_clap2_s is not None
            and timestamp_s >= self._triple_cooldown_until_s
        ):
            since_clap2_ms = (onset_s - self._pending_clap2_s) * 1000.0
            since_clap1_ms = (onset_s - self._pending_clap1_s) * 1000.0
            if 120.0 <= since_clap2_ms <= 650.0 and since_clap1_ms <= self.config.triple_clap_window_ms:
                self._pending_clap1_s = None
                self._pending_clap2_s = None
                self._triple_cooldown_until_s = timestamp_s + self.config.cooldown_ms / 1000.0
                conf = float(np.clip(0.55 + 0.45 * min(1.0, feats.band_ratio_1k_4k / 0.7), 0.55, 0.98))
                return GestureEvent(
                    gesture="triple_clap",
                    confidence=conf,
                    command=self.config.triple_clap_command,
                    timestamp_s=onset_s,
                )

        # 2. Check snap_pair (strictly higher 2.2-6.5 kHz spectral dominance)
        if self.config.snap_pair_enabled and is_snap_like and timestamp_s >= self._snap_cooldown_until_s:
            if self._first_snap_s is None:
                self._first_snap_s = onset_s
                self._first_snap_ratio = snap_ratio
                return None

            interval_ms = (onset_s - self._first_snap_s) * 1000.0
            if interval_ms < self.config.snap_min_interval_ms:
                return None
            if interval_ms > self.config.snap_max_interval_ms:
                self._first_snap_s = onset_s
                self._first_snap_ratio = snap_ratio
                return None

            avg_snap = (self._first_snap_ratio + snap_ratio) * 0.5
            self._first_snap_s = None
            self._snap_cooldown_until_s = timestamp_s + self.config.cooldown_ms / 1000.0
            conf = float(np.clip(0.55 + 0.45 * min(1.0, avg_snap / 0.8), 0.55, 0.98))
            return GestureEvent(
                gesture="snap_pair",
                confidence=conf,
                command=self.config.snap_pair_command,
                timestamp_s=onset_s,
            )

        return None
