"""Hybrid DSP + MFCC double-clap detector with adaptive noise floor & loopback suppression."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from workers.audio_wake.dsp import (
    FRAME_SAMPLES,
    SAMPLE_RATE,
    AdaptiveNoiseFloor,
    ClapFeatures,
    extract_clap_features,
    rms_energy,
)


@dataclass
class ClapConfig:
    sensitivity_multiplier: float = 4.0
    adaptive_noise_floor: bool = True
    min_interval_ms: float = 150.0
    max_interval_ms: float = 650.0
    cooldown_ms: float = 1500.0
    loopback_suppression: bool = True
    min_band_ratio: float = 0.35
    max_duration_ms: float = 175.0
    max_pre_onset_ratio: float = 0.32
    min_peak_rms: float = 0.08
    loopback_ratio_limit: float = 2.0


@dataclass
class ClapProfile:
    mfcc_centroid: list[float]
    mean_band_ratio: float
    mean_interval_ms: float
    mean_peak_db: float
    ambient_rms: float
    noise_floor_db: float
    similarity_threshold: float = 0.78
    samples_trained: int = 0
    version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "ClapProfile":
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            mfcc_centroid=[float(v) for v in data["mfcc_centroid"]],
            mean_band_ratio=float(data["mean_band_ratio"]),
            mean_interval_ms=float(data["mean_interval_ms"]),
            mean_peak_db=float(data["mean_peak_db"]),
            ambient_rms=float(data["ambient_rms"]),
            noise_floor_db=float(data["noise_floor_db"]),
            similarity_threshold=float(data.get("similarity_threshold", 0.78)),
            samples_trained=int(data.get("samples_trained", 0)),
            version=int(data.get("version", 1)),
        )

    def similarity(self, mfcc: np.ndarray) -> float:
        ref = np.asarray(self.mfcc_centroid, dtype=np.float32)
        if ref.shape != mfcc.shape:
            return 0.0
        denom = float(np.linalg.norm(ref) * np.linalg.norm(mfcc))
        if denom <= 1e-9:
            return 0.0
        return float(np.clip(np.dot(ref, mfcc) / denom, -1.0, 1.0))


@dataclass(frozen=True)
class ClapEvent:
    timestamp_s: float
    confidence: float
    interval_ms: float
    band_ratio_1k_4k: float
    peak_db: float
    similarity: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp_s": round(self.timestamp_s, 4),
            "confidence": round(self.confidence, 4),
            "interval_ms": round(self.interval_ms, 1),
            "band_ratio_1k_4k": round(self.band_ratio_1k_4k, 4),
            "peak_db": round(self.peak_db, 2),
            "similarity": round(self.similarity, 4) if self.similarity is not None else None,
        }


@dataclass(frozen=True)
class ImpulseCandidate:
    timestamp_s: float
    features: ClapFeatures
    accepted: bool
    reason: str
    similarity: float | None = None


@dataclass
class _PendingCapture:
    onset_time_s: float
    frames_collected: int
    max_loopback_rms: float


class ClapDetector:
    """Real-time frame-by-frame double-clap detector."""

    def __init__(
        self,
        config: ClapConfig | None = None,
        profile: ClapProfile | None = None,
        sample_rate: int = SAMPLE_RATE,
        frame_samples: int = FRAME_SAMPLES,
    ) -> None:
        self.config = config or ClapConfig()
        self.profile = profile
        self.sample_rate = sample_rate
        self.frame_samples = frame_samples
        self.noise_floor = AdaptiveNoiseFloor(initial_rms=profile.ambient_rms if profile else 0.005)

        # Rolling history of 260 ms before/around onset (16 frames * 16 ms = 256 ms).
        self._pre_buffer_len = max(int(0.28 * sample_rate), frame_samples * 10)
        self._ring = np.zeros(self._pre_buffer_len, dtype=np.float32)
        self._post_frames_target = max(4, int(round((0.105 * sample_rate) / frame_samples)))
        self._capture: _PendingCapture | None = None

        self._first_clap: ImpulseCandidate | None = None
        self._last_impulse_time_s: float = -10.0
        self._cooldown_until_s: float = -10.0
        self.last_candidate: ImpulseCandidate | None = None
        self.last_pair_rejection: dict[str, Any] | None = None

    def set_profile(self, profile: ClapProfile | None) -> None:
        self.profile = profile
        if profile is not None:
            self.noise_floor.ambient_rms = max(0.001, profile.ambient_rms)

    def reset_state(self) -> None:
        self._capture = None
        self._first_clap = None
        self.last_candidate = None
        self.last_pair_rejection = None
        self._ring.fill(0.0)

    def process_frame(
        self,
        frame: np.ndarray,
        timestamp_s: float,
        loopback_rms: float = 0.0,
    ) -> ClapEvent | None:
        """Process one audio frame and emit ClapEvent on a valid double-clap."""
        arr = np.asarray(frame, dtype=np.float32).ravel()
        if arr.size == 0:
            return None

        # Shift rolling history buffer
        n = min(arr.size, self._ring.size)
        self._ring = np.roll(self._ring, -n)
        self._ring[-n:] = arr[-n:]

        frame_rms = rms_energy(arr)
        frame_peak = float(np.max(np.abs(arr)))

        # Only adapt noise floor while not actively capturing a loud impulse.
        if self._capture is None:
            ambient = self.noise_floor.update(frame_rms, enabled=self.config.adaptive_noise_floor)
        else:
            ambient = self.noise_floor.ambient_rms

        if timestamp_s < self._cooldown_until_s:
            self._capture = None
            self._first_clap = None
            return None

        # Expire stale pending first clap
        if self._first_clap is not None:
            elapsed_ms = (timestamp_s - self._first_clap.timestamp_s) * 1000.0
            if elapsed_ms > self.config.max_interval_ms + 140.0:
                self.last_pair_rejection = {
                    "reason": "interval_too_slow",
                    "interval_ms": round(elapsed_ms, 1),
                }
                self._first_clap = None

        onset_threshold = max(self.config.min_peak_rms, ambient * self.config.sensitivity_multiplier)

        if self._capture is None:
            # Minimum re-trigger gap prevents one decaying clap tail from firing twice.
            if frame_peak >= onset_threshold and (timestamp_s - self._last_impulse_time_s) >= 0.11:
                self._capture = _PendingCapture(
                    onset_time_s=timestamp_s,
                    frames_collected=1,
                    max_loopback_rms=loopback_rms,
                )
            return None

        # Continue collecting post-onset decay window.
        self._capture.frames_collected += 1
        self._capture.max_loopback_rms = max(self._capture.max_loopback_rms, loopback_rms)
        if self._capture.frames_collected < self._post_frames_target:
            return None

        cap = self._capture
        self._capture = None
        candidate = self._evaluate_candidate(self._ring.copy(), cap.onset_time_s, cap.max_loopback_rms)
        self.last_candidate = candidate

        if not candidate.accepted:
            return None

        self._last_impulse_time_s = candidate.timestamp_s

        if self._first_clap is None:
            self._first_clap = candidate
            return None

        interval_ms = (candidate.timestamp_s - self._first_clap.timestamp_s) * 1000.0
        if interval_ms < self.config.min_interval_ms:
            self.last_pair_rejection = {
                "reason": "interval_too_fast",
                "interval_ms": round(interval_ms, 1),
            }
            # Too fast: ignore as bounce/echo and keep first clap intact only briefly.
            return None
        if interval_ms > self.config.max_interval_ms:
            self.last_pair_rejection = {
                "reason": "interval_too_slow",
                "interval_ms": round(interval_ms, 1),
            }
            # Too slow: treat this clap as the new first clap of a fresh pair.
            self._first_clap = candidate
            return None

        first = self._first_clap
        self._first_clap = None
        self._cooldown_until_s = timestamp_s + self.config.cooldown_ms / 1000.0

        # Compute composite confidence score (0.5..1.0)
        band_score = min(1.0, ((first.features.band_ratio_1k_4k + candidate.features.band_ratio_1k_4k) * 0.5) / 0.72)
        if first.similarity is not None and candidate.similarity is not None:
            sim_score = max(0.0, (first.similarity + candidate.similarity) * 0.5)
            confidence = 0.45 * band_score + 0.55 * sim_score
        else:
            confidence = 0.65 * band_score + 0.35 * (1.0 - min(1.0, candidate.features.pre_onset_ratio))
        confidence = float(np.clip(confidence, 0.50, 0.99))

        return ClapEvent(
            timestamp_s=candidate.timestamp_s,
            confidence=confidence,
            interval_ms=interval_ms,
            band_ratio_1k_4k=(first.features.band_ratio_1k_4k + candidate.features.band_ratio_1k_4k) * 0.5,
            peak_db=max(first.features.peak_db, candidate.features.peak_db),
            similarity=(
                (first.similarity + candidate.similarity) * 0.5
                if first.similarity is not None and candidate.similarity is not None
                else None
            ),
        )

    def _evaluate_candidate(
        self,
        window: np.ndarray,
        onset_time_s: float,
        loopback_rms: float,
    ) -> ImpulseCandidate:
        feats = extract_clap_features(window, sample_rate=self.sample_rate)

        if self.config.loopback_suppression and loopback_rms > 0.04:
            ratio = feats.rms / max(loopback_rms, 1e-6)
            if ratio < self.config.loopback_ratio_limit:
                return ImpulseCandidate(onset_time_s, feats, False, "suppressed_loopback")

        if feats.band_ratio_1k_4k < self.config.min_band_ratio:
            return ImpulseCandidate(onset_time_s, feats, False, "low_band_ratio")
        if feats.duration_ms > self.config.max_duration_ms:
            return ImpulseCandidate(onset_time_s, feats, False, "too_sustained")
        if feats.pre_onset_ratio > self.config.max_pre_onset_ratio:
            return ImpulseCandidate(onset_time_s, feats, False, "noisy_pre_onset")
        if not feats.passes_basic_gate(
            ambient_rms=self.noise_floor.ambient_rms,
            sensitivity_multiplier=self.config.sensitivity_multiplier,
            min_peak_rms=self.config.min_peak_rms,
            min_band_ratio=self.config.min_band_ratio,
            max_duration_ms=self.config.max_duration_ms,
            max_pre_onset_ratio=self.config.max_pre_onset_ratio,
        ):
            return ImpulseCandidate(onset_time_s, feats, False, "below_energy_gate")

        sim: float | None = None
        if self.profile is not None:
            sim = self.profile.similarity(feats.mfcc)
            if sim < self.profile.similarity_threshold:
                return ImpulseCandidate(onset_time_s, feats, False, "mfcc_mismatch", similarity=sim)

        return ImpulseCandidate(onset_time_s, feats, True, "accepted", similarity=sim)
